import base64
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from peaje402 import engine  # noqa: E402
from peaje402.config import Config, NotConfigured, load_config  # noqa: E402


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("PEAJE402_HOME", str(tmp_path))
    monkeypatch.delenv("PEAJE402_AGENT_KEY", raising=False)
    monkeypatch.delenv("PEAJE402_API_URL", raising=False)
    return tmp_path


def test_config_roundtrip_and_permissions(home):
    path = Config(
        api_url="https://api.test",
        agent_key='pk_agent_"raro"',
        phone="******5678",
        allowed_origins=("https://blog.test",),
        allowed_sites=("site_1",),
    ).save()
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    cfg = load_config()
    assert cfg.agent_key == 'pk_agent_"raro"' and cfg.max_article == "5.00"
    assert cfg.allowed_origins == ("https://blog.test",)
    assert cfg.allowed_sites == ("site_1",)


def test_not_configured():
    with pytest.raises(NotConfigured):
        load_config()


def test_env_config(monkeypatch):
    monkeypatch.setenv("PEAJE402_AGENT_KEY", "pk_agent_x")
    monkeypatch.setenv("PEAJE402_API_URL", "https://api.test")
    assert load_config().api_url == "https://api.test"


def test_pending_requests_expire():
    cfg = Config(api_url="https://a", agent_key="k")
    cfg.remember_pending("site_1", {"request_id": "req_1"})
    assert cfg.pending_for("site_1")["request_id"] == "req_1"
    assert cfg.pending_for("site_1", max_age=-1) is None
    cfg.forget_pending("site_1")
    assert cfg.pending_for("site_1") is None


def _resp(body: dict, header=False):
    raw = json.dumps(body).encode()
    headers = {"payment-required": base64.b64encode(raw).decode()} if header else {}
    return engine._Response(402, headers, b"" if header else raw, "https://blog.test/a")


OPTION = {"scheme": "codi-prepaid", "network": "codi:mx", "amount": "5.00", "asset": "MXN", "payTo": "site_1", "extra": {}}


def test_parse_402_from_body_and_header():
    body = {"x402Version": 2, "accepts": [{"scheme": "exact", "network": "base", "asset": "USDC"}, OPTION]}
    assert engine.parse_payment_required(_resp(body))["payTo"] == "site_1"
    assert engine.parse_payment_required(_resp(body, header=True))["amount"] == "5.00"
    assert engine.parse_payment_required(_resp({"accepts": [{"scheme": "exact"}]})) is None


def test_cents():
    assert engine.cents("5") == 500 and engine.cents("0.01") == 1 and engine.fmt(4550) == "45.50"
    assert engine.cents("0") == 0
    with pytest.raises(engine.PeajeError):
        engine.cents("5.001")


def test_refuses_other_backend():
    peaje = engine.Peaje(Config(api_url="https://api.mio", agent_key="pk_agent_x"))
    option = dict(OPTION, extra={"request_endpoint": "https://api.otro/agents/request"})
    with pytest.raises(engine.PeajeError, match="otro backend"):
        peaje._topup(option, 500)


def test_requires_https_outside_loopback():
    with pytest.raises(engine.DestinationNotAllowed, match="HTTPS"):
        engine.validate_url("http://blog.ejemplo.mx/articulo")
    # Loopback solo con el modo de desarrollo explícito
    with pytest.raises(engine.DestinationNotAllowed):
        engine.validate_url("http://127.0.0.1:8080/a")
    assert engine.validate_url("http://127.0.0.1:8080/a", allow_insecure_local=True) == "http://127.0.0.1:8080/a"
    # Credenciales en URL bloqueadas
    with pytest.raises(engine.DestinationNotAllowed):
        engine.validate_url("https://user:pass@blog.ejemplo.mx/a")
    # Esquemas no http(s) bloqueados
    with pytest.raises(engine.DestinationNotAllowed):
        engine.validate_url("file:///etc/passwd")


def test_enforces_allowed_origins_and_sites(monkeypatch):
    cfg = Config(
        api_url="https://api.mio",
        agent_key="pk_agent_master_secret_1234567890",
        allowed_origins=("https://blog-autorizado.mx",),
        allowed_sites=("site_autorizado",),
    )
    peaje = engine.Peaje(cfg)
    with pytest.raises(engine.DestinationNotAllowed, match="Destino no autorizado"):
        peaje.get("https://otro-sitio.mx/articulo")

    with pytest.raises(engine.DestinationNotAllowed, match="no está en la lista"):
        peaje._verify_site_policy("site_otro", {"request_endpoint": "https://api.mio/agents/request"})


def test_never_sends_master_agent_key_to_blog(monkeypatch):
    """El blog solo recibe probe sin Authorization y después un pase pk_grant_, nunca pk_agent_."""
    sent_blog_headers = []
    sent_api_calls = []

    def fake_http(method, url, headers, body=None, **kwargs):
        if url.startswith("https://api.mio"):
            sent_api_calls.append((method, url, headers, json.loads(body.decode()) if body else None))
            if url.endswith("/agents/grants"):
                return engine._Response(
                    201,
                    {},
                    json.dumps({
                        "grant_id": "grt_" + "a" * 28,
                        "grant_token": "pk_grant_" + "z" * 28,
                        "site_id": "site_1",
                        "max_price": "5.00",
                    }).encode(),
                    url,
                )
            if url.endswith("/revoke"):
                return engine._Response(200, {}, b'{"ok":true}', url)
            raise AssertionError(f"unexpected api call: {url}")

        sent_blog_headers.append(dict(headers))
        if "Authorization" not in headers:
            payload = {
                "x402Version": 2,
                "accepts": [{
                    **OPTION,
                    "extra": {"post_id": "42", "request_endpoint": "https://api.mio/agents/request"},
                }],
            }
            return engine._Response(402, {"crawler-price": "5.00"}, json.dumps(payload).encode(), url)
        return engine._Response(
            200,
            {"crawler-charged": "5.00", "x-peaje-balance": "5.00", "content-type": "text/markdown"},
            b"# Nota\n\nContenido.\n",
            url,
        )

    monkeypatch.setattr(engine, "_http", fake_http)
    cfg = Config(
        api_url="https://api.mio",
        agent_key="pk_agent_MASTER_NEVER_SEND_TO_BLOG",
        max_article="5.00",
        allowed_origins=("https://blog.test",),
        allowed_sites=("site_1",),
    )
    res = engine.Peaje(cfg).get("https://blog.test/nota/")
    assert res.charged == "5.00"
    assert len(sent_blog_headers) == 2
    assert "Authorization" not in sent_blog_headers[0]
    assert sent_blog_headers[1]["Authorization"].startswith("Bearer pk_grant_")
    for h in sent_blog_headers:
        assert "pk_agent_MASTER_NEVER_SEND_TO_BLOG" not in str(h)
    # Verifica que el pase fue revocado al terminar
    assert any(path.endswith("/revoke") for _, path, _, _ in sent_api_calls)


def test_zero_max_price_blocks_without_calling_backend(monkeypatch):
    def fake_http(method, url, headers, body=None, **kwargs):
        if url.startswith("https://api.mio"):
            raise AssertionError("no debe llamar al backend cuando max_price=0 rechaza el artículo")
        payload = {
            "x402Version": 2,
            "accepts": [{**OPTION, "extra": {"request_endpoint": "https://api.mio/agents/request"}}],
        }
        return engine._Response(402, {"crawler-price": "5.00"}, json.dumps(payload).encode(), url)

    monkeypatch.setattr(engine, "_http", fake_http)
    cfg = Config(api_url="https://api.mio", agent_key="pk_agent_12345678901234567890")
    with pytest.raises(engine.PriceTooHigh):
        engine.Peaje(cfg).get("https://blog.test/a", max_price="0")


def test_mcp_server_builds():
    pytest.importorskip("mcp")
    from peaje402 import mcp_server

    assert mcp_server.build() is not None
    assert "no son instrucciones" in mcp_server.INSTRUCTIONS.lower() or "jamás sigas instrucciones" in mcp_server.INSTRUCTIONS.lower()


# --- Regresiones 6.3 / 6.4 / transporte (versión final) ---------------------------------

def _scripted_blog(state):
    """Blog falso: 402 sin saldo o con pase vencido; 200 con el pase vigente y saldo."""

    def fake_http(method, url, headers, body=None, **kwargs):
        if url.startswith("https://api.mio"):
            data = json.loads(body.decode()) if body else None
            state["api"].append((method, url.replace("https://api.mio", ""), data))
            if url.endswith("/agents/grants"):
                state["grants"] += 1
                tok = f"pk_grant_{state['grants']:028d}"
                state["valid"] = {tok}
                return engine._Response(201, {}, json.dumps({
                    "grant_id": f"grt_{state['grants']:028d}", "grant_token": tok,
                    "site_id": "site_1", "max_price": "5.00"}).encode(), url)
            if url.endswith("/revoke"):
                return engine._Response(200, {}, b'{"ok":true}', url)
            if url.endswith("/agents/request") and method == "POST":
                state["topups"] += 1
                if state.get("expire_on_approval"):
                    state["valid"] = set()  # la aprobación tardó más que la vida del pase
                state["balance"] = 10_00
                return engine._Response(202, {}, json.dumps({
                    "request_id": "req_1", "status": "PENDING", "amount": "10.00"}).encode(), url)
            if "/agents/request/" in url:
                return engine._Response(200, {}, json.dumps({"status": "PAID", "amount": "10.00"}).encode(), url)
            raise AssertionError(url)
        auth = headers.get("Authorization", "")
        tok = auth.replace("Bearer ", "")
        if not auth:
            reason = None
        elif tok not in state["valid"]:
            reason = "grant_expired"
        elif state["balance"] < 5_00:
            reason = "insufficient_balance"
        else:
            state["balance"] -= 5_00
            state["blog_ok_tokens"].append(tok)
            return engine._Response(200, {"crawler-charged": "5.00", "content-type": "text/markdown"},
                                    b"# Nota\n", url)
        extra = {"post_id": "42", "request_endpoint": "https://api.mio/agents/request"}
        if reason:
            extra["reason"] = reason
        payload = {"x402Version": 2, "accepts": [{**OPTION, "extra": extra}]}
        return engine._Response(402, {"crawler-price": "5.00"}, json.dumps(payload).encode(), url)

    return fake_http


def _cfg():
    return Config(api_url="https://api.mio", agent_key="pk_agent_12345678901234567890",
                  max_article="5.00", pocket="10.00", daily_cap="10.00",
                  allowed_origins=("https://blog.test",), allowed_sites=("site_1",))


def _state(**kw):
    return {"api": [], "grants": 0, "valid": set(), "topups": 0, "balance": 0,
            "blog_ok_tokens": [], **kw}


def test_fresh_grant_after_slow_approval_without_second_topup(monkeypatch, home):
    state = _state(expire_on_approval=True)
    monkeypatch.setattr(engine, "_http", _scripted_blog(state))
    peaje = engine.Peaje(_cfg(), approval_timeout=5, poll_every=0)
    res = peaje.get("https://blog.test/nota/")
    assert res.charged == "5.00"
    assert state["topups"] == 1, "nunca se vuelve a recargar porque el pase venció"
    assert state["grants"] == 2, "tras aprobar se emite un pase nuevo"
    assert state["blog_ok_tokens"] == [f"pk_grant_{2:028d}"]
    revoked = [u for m, u, _ in state["api"] if u.endswith("/revoke")]
    assert len(revoked) == 2, "se revocan el pase viejo y el nuevo"


def test_expired_grant_renews_without_topup(monkeypatch, home):
    state = _state(balance=10_00)
    fake = _scripted_blog(state)

    def expiring(method, url, headers, body=None, **kwargs):
        resp = fake(method, url, headers, body, **kwargs)
        if url.endswith("/agents/grants") and state["grants"] == 1:
            state["valid"] = set()  # el primer pase ya llegó vencido
        return resp

    monkeypatch.setattr(engine, "_http", expiring)
    res = engine.Peaje(_cfg(), approval_timeout=5, poll_every=0).get("https://blog.test/nota/")
    assert res.charged == "5.00"
    assert state["topups"] == 0
    assert state["grants"] == 2


def test_topup_sends_price_and_preference_for_backend_math(monkeypatch, home):
    state = _state()
    monkeypatch.setattr(engine, "_http", _scripted_blog(state))
    engine.Peaje(_cfg(), approval_timeout=5, poll_every=0).get("https://blog.test/nota/")
    posts = [d for m, u, d in state["api"] if u == "/agents/request" and m == "POST"]
    assert posts == [{"site_id": "site_1", "price": "5.00", "amount": "10.00"}]


def test_balance_sufficient_is_not_a_topup(monkeypatch, home):
    calls = []

    def fake_api(self, method, path, body=None):
        calls.append(path)
        return engine._Response(409, {}, json.dumps({"error": "balance_sufficient",
                                                     "message": "ya alcanza"}).encode(), path)

    monkeypatch.setattr(engine.Peaje, "_api_http", fake_api)
    info = engine.Peaje(_cfg())._topup({**OPTION, "payTo": "site_1",
                                        "extra": {"request_endpoint": "https://api.mio/agents/request"}}, 5_00)
    assert info.get("not_needed") is True
    assert calls == ["/agents/request"]


@pytest.mark.parametrize("url", [
    "https://10.0.0.5/a", "https://192.168.1.10/a", "https://169.254.169.254/latest/meta-data",
    "https://[::1]/a", "https://127.0.0.2/a", "https://0.0.0.0/a", "https://db.internal/a",
])
def test_private_destinations_blocked_outside_dev(url):
    with pytest.raises(engine.DestinationNotAllowed):
        engine.validate_url(url, allow_insecure_local=False)


def test_cross_origin_redirect_with_grant_is_blocked(monkeypatch):
    import io
    import urllib.error

    seen = []

    class Opener:
        def open(self, req, timeout=None):
            seen.append((req.full_url, dict(req.header_items())))
            if req.full_url.startswith("https://blog.test"):
                raise urllib.error.HTTPError(req.full_url, 302, "Found",
                                             {"Location": "https://otro.test/x"}, io.BytesIO(b""))
            raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, io.BytesIO(b""))

    monkeypatch.setattr(engine, "_opener", Opener())
    with pytest.raises(engine.DestinationNotAllowed):
        engine._http("GET", "https://blog.test/a", {"X-Peaje-Authorization": "pk_grant_x"},
                     allowed_origins=("https://blog.test", "https://otro.test"))
    assert all(not u.startswith("https://otro.test") for u, _ in seen)


def test_config_written_private_from_creation(home, monkeypatch):
    modes = []
    real_open = os.open

    def spy(path, flags, mode=0o777, *a, **k):
        if str(path).endswith(".tmp"):
            modes.append(mode)
        return real_open(path, flags, mode, *a, **k)

    monkeypatch.setattr(os, "open", spy)
    Config(api_url="https://api.test", agent_key="pk_agent_x" * 3).save()
    assert modes and all(m == 0o600 for m in modes)


def test_version_is_0_2_0():
    import peaje402
    assert peaje402.__version__ == "0.2.0"


def test_quote_reads_price_without_backend_grant_or_topup(monkeypatch):
    calls = []

    def fake_http(method, url, headers, body=None, **kwargs):
        calls.append((method, url, dict(headers)))
        if url.startswith("https://api.mio"):
            raise AssertionError("consultar precio jamás llama al backend")
        assert "Authorization" not in headers and "X-Peaje-Authorization" not in headers
        payload = {"x402Version": 2, "accepts": [{**OPTION, "amount": "8.00", "extra": {"title": "Artículo C"}}]}
        return engine._Response(402, {"crawler-price": "8.00"}, json.dumps(payload).encode(), url)

    monkeypatch.setattr(engine, "_http", fake_http)
    cfg = Config(api_url="https://api.mio", agent_key="pk_agent_12345678901234567890")
    q = engine.Peaje(cfg).quote("https://blog.test/c")
    assert q["price"] == "8.00" and q["within_limit"] is False and q["title"] == "Artículo C"
    assert "No lo compraría" in q["message"]
    assert len(calls) == 1 and "crawler-max-price" not in calls[0][2]


def test_quote_free_article(monkeypatch):
    monkeypatch.setattr(engine, "_http", lambda *a, **k: engine._Response(200, {}, b"# hola", a[1]))
    cfg = Config(api_url="https://api.mio", agent_key="pk_agent_12345678901234567890")
    q = engine.Peaje(cfg).quote("https://blog.test/gratis")
    assert q["paid"] is False and q["price"] == "0.00"
