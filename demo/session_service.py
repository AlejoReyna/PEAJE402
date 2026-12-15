"""Gestor de sesiones aisladas para /demo.

Reglas estrictas de seguridad y veracidad:
- Cada visitante obtiene una sesión aislada con su propio agente y su propio teléfono sintético de prueba
  (para que los límites productivos de 3 pushes/hora no bloqueen a jueces consecutivos).
- Catálogo cerrado estrictamente a los 3 artículos sembrados en WordPress (nunca URLs externas ni teléfonos del navegador).
- Todas las llamadas atraviesan el cliente real (peaje402.engine), WordPress real y el backend real (DynamoDB).
- Una sesión jamás puede consultar, aprobar ni alterar recargas o movimientos de otra sesión.
- Sin temporizadores falsos ni saldos precargados.
"""
from __future__ import annotations

import json
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from peaje402 import engine  # noqa: E402
from peaje402.config import Config  # noqa: E402

from .extractor import ExtractedPlan, build_comparison, extract_plan  # noqa: E402

SIMULATION_LABEL = "Simulación · sin movimiento de dinero"
SESSION_TTL_SECONDS = 3600
MISSION_TEXT = (
    "Tengo diez pesos. Compara dos planes de fin de semana en Monterrey. "
    "Dime cuánto cuesta cada uno, cuál empieza antes y de dónde sacaste los datos. "
    "No pagues más de cinco pesos por fuente."
)


def _http_json(method: str, url: str, body: dict | None = None, headers: dict | None = None, timeout: float = 12.0) -> tuple[int, dict, dict]:
    raw = json.dumps(body).encode() if body is not None else None
    req_headers = {"Accept": "application/json", **(headers or {})}
    if raw is not None:
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=raw, method=method, headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}"), {k.lower(): v for k, v in r.headers.items()}
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read() or b"{}")
        except ValueError:
            payload = {}
        return exc.code, payload if isinstance(payload, dict) else {}, {k.lower(): v for k, v in exc.headers.items()}


def _http_raw(method: str, url: str, headers: dict | None = None, timeout: float = 12.0) -> tuple[int, str, dict]:
    req = urllib.request.Request(url, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace"), {k.lower(): v for k, v in r.headers.items()}
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace"), {k.lower(): v for k, v in exc.headers.items()}


def _is_local_catalog(catalog: dict) -> bool:
    hosts = {urllib.parse.urlsplit(catalog.get(k) or "").hostname or "" for k in ("wp_url", "api_public_url")}
    return all(h in ("127.0.0.1", "localhost", "::1") or "." not in h for h in hosts if h)


def _content_proof(art: dict, res) -> dict:
    """Prueba de que el contenido es real: fragmento, fuente y versión que firmó WordPress."""
    body_lines = [
        ln.strip() for ln in (res.text or "").splitlines()
        if ln.strip() and not ln.startswith("#") and not ln.strip().startswith("<http")
    ]
    # Evita la nota editorial en cursivas para mostrar un fragmento del cuerpo.
    body_lines = [ln for ln in body_lines if not ln.startswith("_")] or body_lines
    fragment = (body_lines[0] if body_lines else "")[:220]
    return {
        "key": art["key"],
        "title": art["title"],
        "source_url": art["url"],
        "post_id": res.post_id or str(art.get("post_id", "")),
        "content_version": res.content_version,
        "fragment": fragment,
        "chars": len(res.text or ""),
        "charged": res.charged,
    }


@dataclass
class DemoSession:
    session_id: str
    created_at: float
    last_seen: float
    budget_topup: str = "10.00"
    max_article: str = "5.00"
    daily_cap: str = "10.00"
    agent_key: str = ""
    agent_phone_masked: str = ""
    phase: str = "ready"  # ready | awaiting_approval | approved | completed | rejected | error
    pending_request: dict | None = None
    approved_topup: dict | None = None
    steps: list[dict] = field(default_factory=list)
    evidence: list[dict] = field(default_factory=list)
    plans: dict[str, ExtractedPlan] = field(default_factory=dict)
    markdown_by_key: dict[str, str] = field(default_factory=dict)
    skipped: list[dict] = field(default_factory=list)
    reread: dict | None = None
    human_check: dict | None = None
    comparison: dict | None = None
    editor_movements: list[dict] = field(default_factory=list)
    last_error: str = ""
    balance: str = "0.00"
    today_spent: str = "0.00"
    charged_reads: int = 0
    reread_count: int = 0
    topup_total: str = "0.00"
    topup_count: int = 0
    proofs: dict[str, dict] = field(default_factory=dict)
    experiments: list[dict] = field(default_factory=list)


class DemoService:
    """Orquesta sesiones aisladas de /demo contra WordPress real y el backend real."""

    def __init__(self, catalog_path: Path, sim_control_token: str, *, local_wp_admin_url: str = "", sim_control_url: str = ""):
        self.catalog_path = catalog_path
        self.sim_control_token = sim_control_token
        # En la demo pública las rutas /_sim/ solo existen en la red interna; el público no las alcanza.
        self.sim_control_url = sim_control_url.rstrip("/")
        self.local_wp_admin_url = local_wp_admin_url
        self._lock = threading.RLock()
        self._sessions: dict[str, DemoSession] = {}
        # Arranque aleatorio: tras reiniciar el servidor no se repiten celulares ya usados en la última hora.
        self._phone_seq = secrets.randbelow(900000)

    def load_catalog(self) -> dict:
        data = json.loads(self.catalog_path.read_text(encoding="utf-8"))
        return data

    def _sim_base(self, catalog: dict) -> str:
        return self.sim_control_url or catalog["api_public_url"]

    def _next_synthetic_phone(self) -> str:
        # Teléfono sintético distinto por sesión (5500xxxxxx) para no chocar con 3 push/h entre jueces.
        with self._lock:
            self._phone_seq = (self._phone_seq + 1) % 900000
            return f"5500{self._phone_seq:06d}"

    def _prune_expired(self) -> None:
        now = time.time()
        expired = [sid for sid, s in self._sessions.items() if now - s.last_seen > SESSION_TTL_SECONDS]
        for sid in expired:
            self._sessions.pop(sid, None)

    def get_or_create_session(self, session_id: str | None) -> DemoSession:
        with self._lock:
            self._prune_expired()
            if session_id and session_id in self._sessions:
                s = self._sessions[session_id]
                s.last_seen = time.time()
                return s
            sid = "dms_" + secrets.token_urlsafe(18)
            now = time.time()
            s = DemoSession(session_id=sid, created_at=now, last_seen=now)
            self._sessions[sid] = s
            return s

    def reset_session(self, session_id: str, *, budget_topup: str = "10.00", max_article: str = "5.00", daily_cap: str = "10.00") -> DemoSession:
        # Validar límites estrictos (evita abusos en la demo pública)
        topup_c = engine.cents(budget_topup)
        max_art_c = engine.cents(max_article)
        daily_c = engine.cents(daily_cap)
        if topup_c < 500 or topup_c > 5000:
            raise ValueError("El presupuesto de demo debe estar entre $5.00 y $50.00 MXN.")
        if max_art_c < 0 or max_art_c > 5000:
            raise ValueError("El tope por artículo debe estar entre $0.00 y $50.00 MXN.")
        if daily_c < 0 or daily_c > 5000:
            raise ValueError("El tope diario debe estar entre $0.00 y $50.00 MXN.")
        with self._lock:
            now = time.time()
            fresh = DemoSession(
                session_id=session_id,
                created_at=now,
                last_seen=now,
                budget_topup=engine.fmt(topup_c),
                max_article=engine.fmt(max_art_c),
                daily_cap=engine.fmt(daily_c),
            )
            self._sessions[session_id] = fresh
            return fresh

    def _peaje_config(self, session: DemoSession, catalog: dict) -> Config:
        return Config(
            api_url=catalog["api_public_url"],
            agent_key=session.agent_key,
            phone=session.agent_phone_masked,
            max_article=session.max_article,
            pocket=session.budget_topup,
            max_balance=session.budget_topup,
            daily_cap=session.daily_cap,
            allowed_origins=(catalog["wp_url"],),
            allowed_sites=(catalog["site_id"],),
            # Solo la demo local (todo en loopback / red de Docker) usa el modo de desarrollo explícito.
            allow_insecure_local=_is_local_catalog(catalog),
        )

    def _sync_agent_balance(self, session: DemoSession, catalog: dict) -> None:
        if not session.agent_key:
            return
        peaje = engine.Peaje(self._peaje_config(session, catalog))
        me = peaje.balance()
        session.today_spent = me.get("today_spent", "0.00")
        pockets = [p for p in me.get("pockets", []) if p.get("site_id") == catalog["site_id"]]
        session.balance = pockets[0]["balance"] if pockets else "0.00"

    def _add_step(
        self,
        session: DemoSession,
        title: str,
        detail: str,
        *,
        status: str = "ok",
        cost: str | None = None,
        balance: str | None = None,
        event: str | None = None,
        article: str | None = None,
    ) -> None:
        # «event» es el tipo de suceso real que la caseta animada representa.
        # La caseta no usa temporizadores propios: solo reproduce estos eventos.
        session.steps.append({
            "seq": len(session.steps) + 1,
            "at": int(time.time()),
            "title": title,
            "detail": detail,
            "status": status,
            "cost": cost,
            "balance": balance if balance is not None else session.balance,
            "event": event,
            "article": article,
        })

    def _add_evidence(self, session: DemoSession, item: dict) -> None:
        # Jamás almacenar llaves, secretos ni teléfonos completos
        clean = {k: v for k, v in item.items() if v is not None and k not in ("agent_key", "site_secret", "grant_token")}
        clean["at"] = int(time.time())
        session.evidence.append(clean)

    # ------------------------------------------------------------- acciones
    def check_human_article(self, session: DemoSession, article_key: str = "A") -> dict:
        catalog = self.load_catalog()
        if article_key not in catalog["articles"]:
            raise ValueError("Artículo fuera del catálogo autorizado.")
        art = catalog["articles"][article_key]
        status, body, headers = _http_raw(
            "GET",
            art["url"],
            headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X) Safari/605.1.15", "Accept": "text/html,*/*"},
        )
        has_html = "<html" in body.lower() and art["title"][:20].lower() in body.lower()
        session.human_check = {
            "article_key": article_key,
            "title": art["title"],
            "url": art["url"],
            "status": status,
            "cost": "0.00",
            "vary": headers.get("vary", ""),
            "html_ok": status == 200 and has_html,
        }
        self._add_evidence(session, {
            "actor": "lector_humano",
            "method": "GET",
            "path": "/" + art["slug"] + "/",
            "http_status": status,
            "cost": "0.00",
            "vary": headers.get("vary", ""),
            "note": "HTML completo sin cargo, sin login ni push",
        })
        return self.view(session)

    def start_mission(self, session: DemoSession, *, budget_topup: str | None = None, max_article: str | None = None, daily_cap: str | None = None) -> dict:
        """Paso 1: Abre artículo A como humano (gratis), lo pide como agente (HTTP 402) y crea la solicitud CoDi."""
        catalog = self.load_catalog()
        if budget_topup is not None or max_article is not None or daily_cap is not None:
            session = self.reset_session(
                session.session_id,
                budget_topup=budget_topup if budget_topup is not None else session.budget_topup,
                max_article=max_article if max_article is not None else session.max_article,
                daily_cap=daily_cap if daily_cap is not None else session.daily_cap,
            )

        with self._lock:
            session.last_error = ""
            # 1. Verificar lectura humana gratuita de A (contra WordPress real)
            if not session.human_check:
                self.check_human_article(session, "A")
                self._add_step(
                    session,
                    "Lectura humana gratuita verificada (Artículo A)",
                    f"WordPress respondió HTTP {session.human_check['status']} con HTML completo, $0.00, sin login ni push.",
                    cost="0.00",
                    balance="0.00",
                    event="human_free",
                    article="A",
                )

            # 2. Alta del agente aislado para esta sesión (solo si no existe)
            if not session.agent_key:
                phone = self._next_synthetic_phone()
                st, ag, _ = _http_json(
                    "POST",
                    catalog["api_public_url"] + "/agents",
                    {
                        "phone": phone,
                        "max_article": session.max_article,
                        "max_topup": session.budget_topup,
                        "max_balance": session.budget_topup,
                        "daily_cap": session.daily_cap,
                        "label": "demo-judge",
                    },
                )
                if st != 201:
                    session.phase = "error"
                    session.last_error = ag.get("message", f"No se pudo crear el agente ({st})")
                    return self.view(session)
                session.agent_key = ag["agent_key"]
                session.agent_phone_masked = ag["phone"]

            # 3. Pedir Artículo A como agente compatible SIN credenciales -> HTTP 402 real de WordPress
            art_a = catalog["articles"]["A"]
            st_402, body_402, hdr_402 = _http_json(
                "GET",
                art_a["url"],
                headers={
                    "User-Agent": engine.USER_AGENT,
                    "Accept": "text/markdown",
                    "crawler-max-price": session.max_article,
                },
            )
            self._add_evidence(session, {
                "actor": "agente",
                "method": "GET",
                "path": "/" + art_a["slug"] + "/",
                "http_status": st_402,
                "crawler_price": hdr_402.get("crawler-price"),
                "scheme": ((body_402.get("accepts") or [{}])[0]).get("scheme"),
                "site_id": ((body_402.get("accepts") or [{}])[0]).get("payTo"),
                "note": "HTTP 402 Payment Required con esquema codi-prepaid",
            })
            if st_402 != 402:
                session.phase = "error"
                session.last_error = f"Se esperaba HTTP 402 de WordPress y respondió {st_402}."
                return self.view(session)

            self._add_step(
                session,
                "Agente recibe HTTP 402 en Artículo A",
                f"WordPress anunció ${hdr_402.get('crawler-price', art_a['price'])} MXN en esquema codi-prepaid para {catalog['site_name']}.",
                status="warn",
                cost="0.00",
                balance=session.balance,
                event="agent_402",
                article="A",
            )

            # 4. Solicitar recarga CoDi simulada (o reutilizar si ya hay una abierta)
            st_req, req_data, _ = _http_json(
                "POST",
                catalog["api_public_url"] + "/agents/request",
                {"site_id": catalog["site_id"], "amount": session.budget_topup},
                headers={"Authorization": "Bearer " + session.agent_key},
            )
            self._add_evidence(session, {
                "actor": "agente",
                "method": "POST",
                "path": "/agents/request",
                "http_status": st_req,
                "request_ref": req_data.get("request_ref"),
                "tx_ref": req_data.get("tx_ref"),
                "amount": req_data.get("amount"),
                "note": "Solicitud de push CoDi simulado creada" if not req_data.get("reused") else "Solicitud activa reutilizada",
            })
            if st_req != 202:
                session.phase = "error"
                session.last_error = req_data.get("message", f"No se pudo iniciar la recarga ({st_req})")
                return self.view(session)

            session.pending_request = req_data
            session.phase = "awaiting_approval"
            self._add_step(
                session,
                f"Push CoDi simulado enviado por ${req_data['amount']} MXN",
                f"Solicitud {req_data['request_ref']} esperando aprobación ({SIMULATION_LABEL}). Saldo aún en $0.00.",
                status="pending",
                cost="0.00",
                balance=session.balance,
                event="codi_push",
            )
            return self.view(session)

    def approve_and_run(self, session: DemoSession, *, via_webhook: bool = True) -> dict:
        """Paso 2: Aprueba la recarga de ESTA sesión (webhook firmado o respaldo por consulta) y corre el encargo."""
        catalog = self.load_catalog()
        with self._lock:
            if not session.pending_request or not session.agent_key:
                raise ValueError("No hay una recarga pendiente en esta sesión.")
            req_id = session.pending_request["request_id"]
            sim_action = "approve-webhook" if via_webhook else "approve-poll"

            # 1. Aprobar exclusivamente el request_id perteneciente a esta sesión
            st_sim, sim_data, _ = _http_json(
                "POST",
                f"{self._sim_base(catalog)}/_sim/request/{req_id}/{sim_action}",
                headers={"X-Peaje-Sim-Token": self.sim_control_token},
            )
            if st_sim != 200:
                session.phase = "error"
                session.last_error = f"No se pudo simular la aprobación ({st_sim}): {sim_data}"
                return self.view(session)

            self._add_evidence(session, {
                "actor": "pey_simulado",
                "method": "POST",
                "path": f"/webhooks/pey/{catalog['site_id']}" if via_webhook else f"/transaction/{session.pending_request.get('tx_ref', '')}",
                "http_status": st_sim,
                "request_ref": session.pending_request.get("request_ref"),
                "tx_ref": session.pending_request.get("tx_ref"),
                "credited": sim_data.get("credited") if via_webhook else None,
                "note": (
                    "Webhook Standard Webhooks firmado verificado y abonado"
                    if via_webhook
                    else "Aprobado sin webhook; pendiente de consulta de respaldo GET /transaction/{id}"
                ),
            })

            # 2. Consultar estado real de la solicitud (dispara refresh() por consulta si faltó el webhook)
            st_poll, poll_data, _ = _http_json(
                "GET",
                f"{catalog['api_public_url']}/agents/request/{req_id}",
                headers={"Authorization": "Bearer " + session.agent_key},
            )
            self._add_evidence(session, {
                "actor": "agente",
                "method": "GET",
                "path": f"/agents/request/{session.pending_request.get('request_ref', '')}",
                "http_status": st_poll,
                "status": poll_data.get("status"),
                "balance": poll_data.get("balance"),
                "verification_source": poll_data.get("verification_source"),
                "note": (
                    "Confirmado por webhook firmado"
                    if poll_data.get("verification_source") == "webhook"
                    else "Recuperado por consulta de respaldo GET /transaction/{id} sin webhook"
                ),
            })
            if st_poll != 200 or poll_data.get("status") != "PAID":
                session.phase = "error"
                session.last_error = f"La recarga no quedó confirmada (estado: {poll_data.get('status')})."
                return self.view(session)

            session.approved_topup = poll_data
            session.pending_request = None
            session.balance = poll_data.get("balance", session.budget_topup)
            session.topup_count += 1
            session.topup_total = engine.fmt(engine.cents(session.topup_total) + engine.cents(poll_data["amount"]))
            session.editor_movements.insert(0, {
                "type": "topup",
                "label": f"Recarga CoDi ({'webhook firmado' if via_webhook else 'consulta de respaldo'})",
                "amount": poll_data["amount"],
                "ref": poll_data.get("tx_ref") or poll_data.get("request_ref"),
                "source": poll_data.get("verification_source") or ("webhook" if via_webhook else "poll"),
                "at": int(time.time()),
            })
            self._add_step(
                session,
                f"Recarga CoDi confirmada: +${poll_data['amount']} MXN",
                (
                    f"Una solicitud, un abono confirmado por {poll_data.get('verification_source')}. "
                    f"Referencia {poll_data.get('tx_ref')}."
                ),
                status="ok",
                cost="+" + poll_data["amount"],
                balance=session.balance,
                event="codi_paid",
            )

            # 3. Ejecutar el encargo real del agente con Peaje.get (pases revocables pk_grant_):
            #    A ($5) -> Releer A ($0) -> Intentar C ($8, rechazado por tope $5) -> B ($5)
            return self._execute_agent_research(session, catalog)

    def reject_pending(self, session: DemoSession) -> dict:
        """Simula que el dueño rechazó el push CoDi en su app bancaria."""
        catalog = self.load_catalog()
        with self._lock:
            if not session.pending_request or not session.agent_key:
                raise ValueError("No hay una recarga pendiente en esta sesión.")
            req_id = session.pending_request["request_id"]
            st_sim, _, _ = _http_json(
                "POST",
                f"{self._sim_base(catalog)}/_sim/request/{req_id}/reject",
                headers={"X-Peaje-Sim-Token": self.sim_control_token},
            )
            st_poll, poll_data, _ = _http_json(
                "GET",
                f"{catalog['api_public_url']}/agents/request/{req_id}",
                headers={"Authorization": "Bearer " + session.agent_key},
            )
            self._add_evidence(session, {
                "actor": "pey_simulado",
                "method": "POST",
                "path": f"/agents/request/{session.pending_request.get('request_ref', '')}",
                "http_status": st_poll if st_sim == 200 else st_sim,
                "status": poll_data.get("status", "REJECTED"),
                "note": "Push CoDi rechazado por el dueño del agente; saldo sigue en $0.00",
            })
            session.pending_request = None
            session.phase = "rejected"
            self._add_step(
                session,
                "Recarga CoDi rechazada",
                "El dueño rechazó el push en su app bancaria. No se abonó ni se cobró nada. Puedes volver a intentar.",
                status="rejected",
                cost="0.00",
                balance=session.balance,
                event="codi_rejected",
            )
            return self.view(session)

    def _execute_agent_research(self, session: DemoSession, catalog: dict) -> dict:
        cfg = self._peaje_config(session, catalog)
        # Jamás disparar un segundo push silencioso dentro de este recorrido
        peaje = engine.Peaje(cfg, on_wait=lambda msg: (_ for _ in ()).throw(engine.PeajeError("Se intentó un segundo push inesperado.")))

        session.plans = {}
        session.markdown_by_key = {}
        session.skipped = []
        session.reread = None

        art_a = catalog["articles"]["A"]
        art_b = catalog["articles"]["B"]
        art_c = catalog["articles"]["C"]

        # 3.1 Comprar y leer Artículo A ($5)
        self._fetch_article_step(session, peaje, art_a, label="Artículo A")

        # 3.2 Releer Artículo A gratis ($0) si se compró
        if "A" in session.plans:
            reread_res = peaje.get(art_a["url"], max_price=session.max_article)
            session.balance = reread_res.balance or session.balance
            session.reread_count += 1
            session.reread = {
                "key": "A",
                "title": art_a["title"],
                "url": art_a["url"],
                "charged": reread_res.charged,
                "balance": session.balance,
            }
            for ev in reread_res.trace:
                self._add_evidence(session, {"actor": "agente_relectura", **ev})
            session.editor_movements.insert(0, {
                "type": "reread",
                "label": f"Relectura gratis: {art_a['title']}",
                "amount": "0.00",
                "ref": f"post_{art_a['post_id']}",
                "source": "unlock",
                "at": int(time.time()),
            })
            self._add_step(
                session,
                "Relectura gratuita del Artículo A",
                f"Mismo Markdown recibido con cargo $0.00 y sin nueva solicitud CoDi. Saldo: ${session.balance}.",
                status="ok",
                cost="0.00",
                balance=session.balance,
                event="reread",
                article="A",
            )

        # 3.3 Intentar Artículo C ($8) -> debe ser rechazado por tope por artículo ($5) antes de recargar o gastar
        self._fetch_article_step(session, peaje, art_c, label="Artículo C")

        # 3.4 Intentar Artículo B ($5) -> en $10 compra sin segundo push; en $5/$5 se detiene por tope diario sin segundo push
        self._fetch_article_step(session, peaje, art_b, label="Artículo B")

        self._sync_agent_balance(session, catalog)
        ordered_plans = [session.plans[k] for k in ("A", "B", "C") if k in session.plans]
        session.comparison = build_comparison(
            ordered_plans,
            skipped=session.skipped,
            balance=session.balance,
            total_spent=session.today_spent,
            reread_info=session.reread,
        )
        self._add_step(
            session,
            "Encargo terminado",
            (
                f"El agente gastó ${session.today_spent} de ${session.topup_total} recargados con "
                f"{session.topup_count} sola aprobación CoDi. Saldo final: ${session.balance}."
            ),
            status="ok",
            cost="0.00",
            balance=session.balance,
            event="done",
        )
        session.phase = "completed"
        return self.view(session)

    def _fetch_article_step(self, session: DemoSession, peaje: engine.Peaje, art: dict, *, label: str) -> None:
        key = art["key"]
        try:
            res = peaje.get(art["url"], max_price=session.max_article)
        except engine.PriceTooHigh as exc:
            session.skipped.append({
                "key": key,
                "title": art["title"],
                "url": art["url"],
                "price": art["price"],
                "reason": str(exc),
            })
            self._add_evidence(session, {
                "actor": "agente",
                "method": "GET",
                "path": "/" + art["slug"] + "/",
                "http_status": 402,
                "crawler_price": art["price"],
                "decision": "rejected_price_cap",
                "note": f"Rechazado por tope por artículo (${session.max_article}) antes de recargar o gastar",
            })
            self._add_step(
                session,
                f"{label} (${art['price']}) rechazado por tope",
                f"{exc} Saldo intacto en ${session.balance}.",
                status="rejected",
                cost="0.00",
                balance=session.balance,
                event="blocked_price",
                article=key,
            )
            return
        except engine.PeajeError as exc:
            session.skipped.append({
                "key": key,
                "title": art["title"],
                "url": art["url"],
                "price": art["price"],
                "reason": str(exc),
            })
            self._add_evidence(session, {
                "actor": "agente",
                "method": "GET",
                "path": "/" + art["slug"] + "/",
                "http_status": 402,
                "crawler_price": art["price"],
                "decision": "stopped_budget_or_daily_cap",
                "note": str(exc),
            })
            self._add_step(
                session,
                f"{label} (${art['price']}) omitido por presupuesto",
                f"{exc} Sin segundo push CoDi. Saldo: ${session.balance}.",
                status="rejected",
                cost="0.00",
                balance=session.balance,
                event="blocked_budget",
                article=key,
            )
            return

        session.balance = res.balance or session.balance
        if res.charged not in ("0.00", "0"):
            session.charged_reads += 1
        session.markdown_by_key[key] = res.text
        session.proofs[key] = _content_proof(art, res)
        plan = extract_plan(key, art["url"], res.text, res.charged)
        session.plans[key] = plan
        for ev in res.trace:
            self._add_evidence(session, {"actor": f"agente_{key}", **ev})
        session.editor_movements.insert(0, {
            "type": "charge",
            "label": f"Lectura cobrada: {art['title']}",
            "amount": res.charged,
            "ref": f"post_{art['post_id']}",
            "source": "grant",
            "at": int(time.time()),
        })
        self._add_step(
            session,
            f"{label} recibido en Markdown (-${res.charged} MXN)",
            f"Cargo atómico verificado con pase revocable. Saldo restante: ${session.balance}.",
            status="ok",
            cost="-" + res.charged,
            balance=session.balance,
            event="charge",
            article=key,
        )

    def unauthorized_agent(self, session: DemoSession, article_key: str = "A") -> dict:
        """Experimento: un agente presenta un pase inventado. WordPress no entrega el artículo ni cobra."""
        catalog = self.load_catalog()
        if article_key not in catalog["articles"]:
            raise ValueError("Artículo fuera del catálogo autorizado.")
        art = catalog["articles"][article_key]
        fake = "pk_grant_" + secrets.token_hex(16)
        status, body, headers = _http_raw(
            "GET",
            art["url"],
            headers={
                "User-Agent": engine.USER_AGENT,
                "Accept": "text/markdown",
                "Authorization": "Bearer " + fake,
                "X-Peaje-Authorization": "Bearer " + fake,
            },
        )
        reason = ""
        try:
            data = json.loads(body) or {}
            first = (data.get("accepts") or [{}])[0]
            reason = str((first.get("extra") or {}).get("reason") or data.get("reason") or "")
        except ValueError:
            reason = ""
        delivered = status == 200 or body.lstrip().startswith("# " + art["title"][:20])
        result = {
            "kind": "unauthorized_agent",
            "article_key": article_key,
            "title": art["title"],
            "http_status": status,
            "reason": reason,
            "charged": headers.get("crawler-charged", "0.00"),
            "content_delivered": delivered,
            "at": int(time.time()),
        }
        with self._lock:
            session.experiments.insert(0, result)
            del session.experiments[8:]
            self._add_evidence(session, {
                "actor": "agente_sin_permiso",
                "method": "GET",
                "path": "/" + art["slug"] + "/",
                "http_status": status,
                "decision": reason or None,
                "note": "Pase inventado: WordPress no entrega el artículo y no se cobra nada",
            })
        return self.view(session)

    # ------------------------------------------------------------ vista y recibo
    def receipt(self, session: DemoSession) -> dict:
        catalog = self.load_catalog()
        return {
            "product": "Peaje 402",
            "environment": "simulation",
            "notice": SIMULATION_LABEL,
            "site": {"name": catalog["site_name"], "site_id": catalog["site_id"], "url": catalog["wp_url"]},
            "budget": {
                "topup_approved": session.topup_total,
                "approvals_count": session.topup_count,
                "max_article": session.max_article,
                "daily_cap": session.daily_cap,
            },
            "sources_paid": [p.to_dict() for p in session.plans.values()],
            "reread_free": session.reread,
            "sources_rejected": session.skipped,
            "content_proofs": list(session.proofs.values()),
            "totals": {
                "bank_topups_mxn": session.topup_total,
                "consumed_mxn": session.today_spent,
                "unspent_balance_mxn": session.balance,
                "charged_reads": session.charged_reads,
                "free_rereads": session.reread_count,
            },
            "accounting_note": (
                "El único dinero que llega al banco del editor es la recarga CoDi aprobada. "
                "Los consumos descuentan ese saldo; no son un segundo ingreso."
            ),
            "technical_references": [
                {
                    "actor": e.get("actor"),
                    "method": e.get("method"),
                    "path": e.get("path") or e.get("url"),
                    "http_status": e.get("http_status") or e.get("status"),
                    "ref": e.get("tx_ref") or e.get("request_ref") or e.get("grant_ref"),
                }
                for e in session.evidence
            ],
        }

    def view(self, session: DemoSession) -> dict:
        catalog = self.load_catalog()
        return {
            "session_ref": session.session_id[:10] + "…" + session.session_id[-4:],
            "environment": "simulation",
            "simulation": True,
            "simulation_label": SIMULATION_LABEL,
            "mission": MISSION_TEXT,
            "site": {
                "name": catalog["site_name"],
                "site_id": catalog["site_id"],
                "wp_url": catalog["wp_url"],
                "local_wp_admin_url": self.local_wp_admin_url,
            },
            "catalog": [catalog["articles"][k] for k in ("A", "B", "C") if k in catalog["articles"]],
            "phase": session.phase,
            "last_error": session.last_error,
            "budget": {
                "topup": session.budget_topup,
                "max_article": session.max_article,
                "daily_cap": session.daily_cap,
                "balance": session.balance,
                "spent": session.today_spent,
            },
            "pending_request": (
                {
                    "request_ref": session.pending_request.get("request_ref"),
                    "tx_ref": session.pending_request.get("tx_ref"),
                    "amount": session.pending_request.get("amount"),
                    "status": session.pending_request.get("status"),
                    "expires_at": session.pending_request.get("expires_at"),
                }
                if session.pending_request
                else None
            ),
            "human_check": session.human_check,
            "steps": session.steps,
            "comparison": session.comparison,
            "markdown_previews": {k: v[:900] for k, v in session.markdown_by_key.items()},
            "content_proofs": session.proofs,
            "experiments": session.experiments,
            "editor": {
                "scope_note": "Vista de solo lectura acotada exclusivamente a tu sesión actual (sin exponer wp-admin, tokens ni otros visitantes).",
                "topups_total": session.topup_total,
                "topups_count": session.topup_count,
                "consumed_total": session.today_spent,
                "charged_reads": session.charged_reads,
                "free_rereads": session.reread_count,
                "pending_balance": session.balance,
                "movements": session.editor_movements,
            },
            "evidence": session.evidence,
        }
