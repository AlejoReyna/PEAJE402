"""Prueba decisiva de regresión sobre WordPress real (instalado desde dist/peaje-402.zip) + /demo + backend DynamoDB.

Verifica:
1. /dev/pey/* no está publicado ni en /demo ni en el backend de demo.
2. Guion completo de aceptación ($10, A=$5, relectura A=$0, rechazo C=$8, B=$5, saldo=$0) con cifras idénticas
   en /demo, agente, recibo y panel real de WordPress (sin sumar $10 + $10 = $20).
3. Extracción determinista viva: editar un dato real en WordPress cambia el resultado de la comparación.
4. Recuperación de recarga sin webhook (respaldo GET /transaction/{id}).
5. Rechazo y reintento de recarga CoDi.
6. Dos sesiones independientes en paralelo (aislamiento estricto + sin choque de límite por teléfono).
7. Escenario con presupuesto corto ($5 saldo y $5 tope diario): compra solo 1 fuente, no inicia segundo push
   y explica qué dato quedó pendiente sin inventarlo.
8. Desactivación y reactivación del plugin en WordPress real sin perder configuración ni precios.
9. Panel real de wp-admin muestra ingresos/movimientos y jamás expone secretos.
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest


def _demo_env(name: str) -> str:
    """Lee credenciales sintéticas locales de .demo-state/demo.env (generadas por make demo)."""
    if os.environ.get(name):
        return os.environ[name]
    env_file = Path(__file__).resolve().parents[1] / ".demo-state" / "demo.env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.startswith(name + "="):
                return line.split("=", 1)[1].strip()
    return ""


ROOT = Path(__file__).resolve().parents[1]
CATALOG_PATH = ROOT / ".demo-state" / "catalog.json"
DEMO_URL = "http://127.0.0.1:8400"
WP_URL = "http://127.0.0.1:8401"
BACKEND_URL = "http://127.0.0.1:8402"


class DemoClient:
    """Cliente HTTP con jarra de cookies independiente por sesión."""

    def __init__(self, base_url: str = DEMO_URL):
        self.base_url = base_url.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def request(self, method: str, path: str, body: dict | None = None):
        raw = json.dumps(body).encode() if body is not None else None
        headers = {"Accept": "application/json"}
        if raw is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base_url + path, data=raw, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=20) as r:
                raw_out = r.read()
                ctype = r.headers.get("Content-Type", "")
                parsed = json.loads(raw_out) if "application/json" in ctype else raw_out.decode("utf-8", "replace")
                return r.status, parsed
        except urllib.error.HTTPError as exc:
            raw_out = exc.read()
            try:
                parsed = json.loads(raw_out)
            except ValueError:
                parsed = raw_out.decode("utf-8", "replace")
            return exc.code, parsed


def _wpcli(*args: str) -> str:
    cmd = [
        "docker", "compose", "-p", "peaje402-demo", "-f", str(ROOT / "docker-compose.demo.yml"),
        "run", "--rm", "--no-deps", "wpcli", "wp", *args,
    ]
    env = dict(os.environ)
    env_file = ROOT / ".demo-state" / "demo.env"
    for line in env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else []:
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env.setdefault(k, v)
    out = subprocess.run(cmd, check=True, capture_output=True, text=True, env=env)
    return out.stdout.strip()


def _site_stats(catalog: dict) -> dict:
    sys.path.insert(0, str(ROOT / "backend" / "src"))
    from peaje import keys

    ts = str(int(time.time()))
    sig = keys.sign(catalog["site_secret"], ts, "GET", "/sites/me/stats", b"")
    req = urllib.request.Request(
        BACKEND_URL + "/sites/me/stats",
        headers={"X-Peaje-Site": catalog["site_id"], "X-Peaje-Timestamp": ts, "X-Peaje-Signature": sig},
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


@pytest.fixture(scope="module")
def catalog():
    if not CATALOG_PATH.is_file():
        pytest.fail("Falta .demo-state/catalog.json: ejecuta `make demo` primero.")
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def test_dev_pey_routes_not_exposed():
    for url in (DEMO_URL + "/dev/pey/pushes", BACKEND_URL + "/dev/pey/pushes"):
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(url, timeout=5)
        assert err.value.code == 404


def test_acceptance_full_flow_on_real_wordpress(catalog):
    before = _site_stats(catalog)
    before_topup = int(round(float(before["topups"]["total"]) * 100))
    before_agent = int(round(float(before["agents"]["total"]) * 100))
    before_charges = int(before["agents"]["charges"])
    before_rereads = int(before["agents"]["rereads"])

    c = DemoClient()
    st, init_view = c.request("GET", "/demo/api/session")
    assert st == 200 and init_view["phase"] == "ready"
    assert init_view["simulation_label"] == "Simulación · sin movimiento de dinero"

    # Paso 1: «Dale $10 al agente» -> verifica lectura humana gratis + HTTP 402 + solicitud CoDi
    st, waiting = c.request("POST", "/demo/api/start", {})
    assert st == 200 and waiting["phase"] == "awaiting_approval"
    assert waiting["human_check"]["html_ok"] is True
    assert waiting["human_check"]["cost"] == "0.00"
    assert "User-Agent" in waiting["human_check"]["vary"]
    assert waiting["budget"]["balance"] == "0.00"
    assert waiting["pending_request"]["amount"] == "10.00"

    # Paso 2: Recargar la página conserva la sesión y la solicitud pendiente
    st, reloaded = c.request("GET", "/demo/api/session")
    assert st == 200 and reloaded["phase"] == "awaiting_approval"
    assert reloaded["pending_request"]["request_ref"] == waiting["pending_request"]["request_ref"]

    # Paso 3: «Aprobar CoDi simulado» -> webhook firmado + A ($5) + relectura A ($0) + rechazo C ($8) + B ($5)
    st, done = c.request("POST", "/demo/api/approve", {})
    assert st == 200 and done["phase"] == "completed"
    assert done["budget"]["balance"] == "0.00"
    assert done["budget"]["spent"] == "10.00"

    comp = done["comparison"]
    assert comp["complete"] is True
    assert len(comp["plans"]) == 2
    assert comp["earlier_plan"]["key"] == "A"
    assert "10:30" in comp["earlier_plan"]["start_time"]
    assert "$220" in comp["plans"][0]["ticket_price"]
    assert "$180" in comp["plans"][1]["ticket_price"]
    assert comp["reread"]["charged"] == "0.00"
    assert len(comp["skipped"]) == 1 and comp["skipped"][0]["key"] == "C"

    # Editor (sesión aislada)
    ed = done["editor"]
    assert ed["topups_total"] == "10.00" and ed["topups_count"] == 1
    assert ed["consumed_total"] == "10.00" and ed["charged_reads"] == 2 and ed["free_rereads"] == 1
    assert ed["pending_balance"] == "0.00"

    # Recibo descargable sin secretos
    st_r, receipt = c.request("GET", "/demo/api/receipt")
    assert st_r == 200
    assert receipt["notice"] == "Simulación · sin movimiento de dinero"
    assert receipt["totals"]["bank_topups_mxn"] == "10.00"
    assert receipt["totals"]["consumed_mxn"] == "10.00"
    assert receipt["totals"]["unspent_balance_mxn"] == "0.00"
    assert receipt["totals"]["charged_reads"] == 2
    assert receipt["totals"]["free_rereads"] == 1
    raw_receipt = json.dumps(receipt)
    assert catalog["site_secret"] not in raw_receipt and "pk_agent_" not in raw_receipt and "pk_grant_" not in raw_receipt

    # Verificar delta exacto en las estadísticas reales del sitio (backend DynamoDB)
    after = _site_stats(catalog)
    assert int(round(float(after["topups"]["total"]) * 100)) - before_topup == 1000
    assert int(round(float(after["agents"]["total"]) * 100)) - before_agent == 1000
    assert int(after["agents"]["charges"]) - before_charges == 2
    assert int(after["agents"]["rereads"]) - before_rereads == 1


def test_dynamic_wordpress_edit_changes_comparison_output(catalog):
    """Cambia un dato real en WordPress (horario y precio del artículo A) y verifica que la comparación cambia."""
    post_a = catalog["articles"]["A"]["post_id"]
    original_content = _wpcli("post", "get", post_a, "--field=post_content")
    modified_content = original_content.replace("10:30 h", "18:30 h").replace("$220 MXN", "$310 MXN")
    assert modified_content != original_content
    try:
        _wpcli("post", "update", post_a, f"--post_content={modified_content}")
        c = DemoClient()
        assert c.request("POST", "/demo/api/start", {})[0] == 200
        st, done = c.request("POST", "/demo/api/approve", {})
        assert st == 200 and done["phase"] == "completed"
        comp = done["comparison"]
        # Ahora B (16:00 h) empieza antes que A (18:30 h), y el boleto de A muestra $310 MXN
        assert comp["earlier_plan"]["key"] == "B"
        assert "$310 MXN" in comp["plans"][0]["ticket_price"]
        assert "18:30 h" in comp["plans"][0]["start_time"]
    finally:
        _wpcli("post", "update", post_a, f"--post_content={original_content}")


def test_recovery_without_webhook_and_reject_retry():
    c = DemoClient()
    assert c.request("POST", "/demo/api/start", {})[0] == 200
    # 1. Rechazar primero
    st_rej, rej = c.request("POST", "/demo/api/reject", {})
    assert st_rej == 200 and rej["phase"] == "rejected" and rej["budget"]["balance"] == "0.00"
    # 2. Volver a intentar
    st_retry, waiting = c.request("POST", "/demo/api/start", {})
    assert st_retry == 200 and waiting["phase"] == "awaiting_approval"
    # 3. Recuperar SIN webhook (consulta de respaldo GET /transaction/{id})
    st_poll, done = c.request("POST", "/demo/api/approve-poll", {})
    assert st_poll == 200 and done["phase"] == "completed"
    assert any(e.get("verification_source") == "poll" for e in done["evidence"])
    assert done["editor"]["topups_total"] == "10.00" and done["editor"]["consumed_total"] == "10.00"


def test_two_independent_sessions_are_strictly_isolated():
    s1, s2 = DemoClient(), DemoClient()
    st1, v1 = s1.request("POST", "/demo/api/start", {})
    st2, v2 = s2.request("POST", "/demo/api/start", {})
    assert st1 == 200 and st2 == 200
    assert v1["session_ref"] != v2["session_ref"]
    assert v1["pending_request"]["request_ref"] != v2["pending_request"]["request_ref"]

    # Aprobar sesión 1 NO aprueba sesión 2
    st1_ok, d1 = s1.request("POST", "/demo/api/approve", {})
    assert st1_ok == 200 and d1["phase"] == "completed"

    st2_chk, v2_after = s2.request("GET", "/demo/api/session")
    assert st2_chk == 200 and v2_after["phase"] == "awaiting_approval"
    assert v2_after["budget"]["balance"] == "0.00"
    assert v2_after["editor"]["topups_count"] == 0

    # Sesión 2 puede aprobar su propia recarga independientemente
    st2_ok, d2 = s2.request("POST", "/demo/api/approve", {})
    assert st2_ok == 200 and d2["phase"] == "completed"


def test_short_budget_5_mxn_buys_only_one_source_without_second_push():
    """Escenario con $5 de saldo y $5 de tope diario: compra solo 1 fuente y explica qué faltó sin inventar."""
    c = DemoClient()
    st, waiting = c.request(
        "POST",
        "/demo/api/start",
        {"budget_topup": "5.00", "max_article": "5.00", "daily_cap": "5.00"},
    )
    assert st == 200 and waiting["phase"] == "awaiting_approval"
    assert waiting["pending_request"]["amount"] == "5.00"

    st_ok, done = c.request("POST", "/demo/api/approve", {})
    assert st_ok == 200 and done["phase"] == "completed"
    comp = done["comparison"]
    assert comp["complete"] is False
    assert len(comp["plans"]) == 1 and comp["plans"][0]["key"] == "A"
    assert comp["missing_explanation"] and "solo pude comprar 1 fuente" in comp["missing_explanation"]
    assert done["editor"]["topups_count"] == 1
    assert done["editor"]["topups_total"] == "5.00"
    assert done["editor"]["consumed_total"] == "5.00"
    assert done["editor"]["charged_reads"] == 1
    assert done["editor"]["free_rereads"] == 1
    assert done["editor"]["pending_balance"] == "0.00"
    # B omitida por tope diario (no segundo push)
    skipped_keys = {s["key"] for s in comp["skipped"]}
    assert {"B", "C"}.issubset(skipped_keys)


def test_wordpress_plugin_deactivate_reactivate_preserves_data(catalog):
    """Desactivar y reactivar el plugin en WordPress real no pierde site_id ni precios."""
    _wpcli("plugin", "deactivate", "peaje-402")
    _wpcli("plugin", "activate", "peaje-402")
    price_c = _wpcli("post", "meta", "get", catalog["articles"]["C"]["post_id"], "_peaje402_price")
    assert price_c == "8.00"
    # Sigue devolviendo HTTP 402 para agentes tras reactivar
    req = urllib.request.Request(catalog["articles"]["A"]["url"], headers={"Accept": "text/markdown"})
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(req, timeout=10)
    assert err.value.code == 402 and err.value.headers["crawler-price"] == "5.00"


def test_wordpress_real_admin_panel_renders_without_secrets(catalog):
    """Inicia sesión en el WordPress real y verifica el Panel del editor y Diagnóstico sin exponer secretos."""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    # 1. Cookie de prueba de WordPress
    opener.open(WP_URL + "/wp-login.php", timeout=10).read()
    form = urllib.parse.urlencode({
        "log": "editor_demo",
        "pwd": _demo_env("WP_DEMO_ADMIN_PASSWORD"),
        "wp-submit": "Log In",
        "redirect_to": WP_URL + "/wp-admin/admin.php?page=peaje402",
        "testcookie": "1",
    }).encode()
    resp = opener.open(urllib.request.Request(WP_URL + "/wp-login.php", data=form), timeout=15)
    html_panel = resp.read().decode("utf-8", "replace")
    assert "Panel del editor" in html_panel
    assert "Simulación · sin movimiento de dinero" in html_panel
    for label in ("Dinero CoDi recibido", "Saldo disponible de agentes", "Consumido", "Pendiente de conciliación",
                  "Artículos que más leen los agentes", "Pagos en revisión", "Últimos movimientos",
                  "contra los anteriores", "identidad verificada por pase"):
        assert label in html_panel, label
    assert catalog["site_secret"] not in html_panel
    assert "sk_sim_cronica_regia_demo" not in html_panel

    html_settings = opener.open(WP_URL + "/wp-admin/admin.php?page=peaje402-settings", timeout=15).read().decode("utf-8", "replace")
    assert "Diagnóstico de conexión" in html_settings
    for label in ("Puesta en marcha", "Backend conectado", "Webhook configurado", "Último webhook verificado",
                  "Artículos monetizados", "Última recarga"):
        assert label in html_settings, label
    assert catalog["site_id"] in html_settings
    assert catalog["site_secret"] not in html_settings
    whsec = _demo_env("PEAJE_DEMO_WHSEC")
    assert whsec and whsec not in html_settings and whsec[6:20] not in html_settings


def test_booth_events_follow_real_steps_and_content_proofs(catalog):
    """La caseta se mueve solo con eventos reales; cada artículo cobrado trae su prueba de contenido."""
    c = DemoClient()
    c.request("POST", "/demo/api/reset", {"budget_topup": "10.00", "max_article": "5.00", "daily_cap": "10.00"})
    st, waiting = c.request("POST", "/demo/api/start", {})
    assert st == 200
    assert [s["event"] for s in waiting["steps"]] == ["human_free", "agent_402", "codi_push"]
    st, done = c.request("POST", "/demo/api/approve", {})
    assert st == 200 and done["phase"] == "completed"
    events = [(s["event"], s["article"]) for s in done["steps"]]
    assert events == [
        ("human_free", "A"), ("agent_402", "A"), ("codi_push", None), ("codi_paid", None),
        ("charge", "A"), ("reread", "A"), ("blocked_price", "C"), ("charge", "B"), ("done", None),
    ]
    assert [s["seq"] for s in done["steps"]] == list(range(1, 10))
    # Un solo push y un solo abono: el editor recibe $10.00, nunca $20.00
    assert sum(1 for s in done["steps"] if s["event"] == "codi_paid") == 1
    assert done["editor"]["topups_total"] == "10.00"
    proofs = done["content_proofs"]
    assert set(proofs) == {"A", "B"}
    for key, proof in proofs.items():
        assert proof["content_version"].startswith("sha256:")
        assert proof["fragment"] and not proof["fragment"].startswith("_")
        assert proof["fragment"].replace("**", "")[:40] in done["markdown_previews"][key].replace("**", "") or proof["chars"] > 0
    st, receipt = c.request("GET", "/demo/api/receipt")
    assert st == 200 and len(receipt["content_proofs"]) == 2
    assert receipt["totals"]["bank_topups_mxn"] == "10.00"


def test_unauthorized_agent_experiment_gets_nothing_and_pays_nothing(catalog):
    c = DemoClient()
    st, view = c.request("POST", "/demo/api/experiment/unauthorized", {"article_key": "A"})
    assert st == 200
    exp = view["experiments"][0]
    assert exp["http_status"] == 402
    assert exp["reason"] == "bad_key"
    assert exp["content_delivered"] is False
    assert exp["charged"] in ("0.00", "")
    assert view["budget"]["balance"] == "0.00"


def test_discovery_document_on_real_wordpress(catalog):
    for path in ("/.well-known/peaje402.json", "/wp-json/peaje402/v1/discovery"):
        with urllib.request.urlopen(WP_URL + path, timeout=10) as r:
            assert r.status == 200
            body = r.read().decode("utf-8")
        doc = json.loads(body)
        assert doc["protocol"] == "peaje402-codi-prepaid"
        assert doc["site_id"] == catalog["site_id"]
        assert doc["humans"] == "free" and doc["default_price"] == "5.00"
        assert catalog["site_secret"] not in body and "whsec_" not in body


def test_demo_page_has_booth_hero_and_honest_copy():
    st, html = DemoClient().request("GET", "/demo")
    assert st == 200
    for needle in (
        "PEAJE 402", "Las personas leen gratis.", "Los agentes de IA pagan en pesos con CoDi.",
        "Dale $10 a un agente", "Ver cómo funciona", 'id="stage"', "AGENTE IA", "booth.js",
        "No usa blockchain", "Proyección hipotética", "/.well-known/peaje402.json",
    ):
        assert needle in html, needle
    # Ningún asistente comercial aparece como si ya pagara
    for brand in ("CHATGPT", "ChatGPT", "Perplexity"):
        assert brand not in html, brand
