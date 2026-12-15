#!/usr/bin/env python3
"""Servidor web aislado de la demostración /demo de Peaje 402.

  .venv/bin/python -m demo.server --port 8400

Solo escucha en loopback por defecto (127.0.0.1:8400). Nunca expone /dev/pey/*,
nunca acepta URLs externas ni teléfonos, y aísla cada visitante en su propia sesión HttpOnly.
"""
from __future__ import annotations

import argparse
import http.cookies
import json
import mimetypes
import os
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from demo.session_service import DemoService  # noqa: E402



class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _reachable(url: str) -> bool:
    """True si el servicio responde (2xx o una redirección propia); no sigue redirecciones."""
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(url, timeout=3) as r:
            return 200 <= r.status < 400
    except urllib.error.HTTPError as exc:
        return 300 <= exc.code < 400
    except Exception:
        return False

STATIC_DIR = Path(__file__).resolve().parent / "static"
TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "demo.html"
SESSION_COOKIE = "peaje_demo_session"


def make_handler(service: DemoService):
    class Handler(BaseHTTPRequestHandler):
        def _session(self):
            cookie_hdr = self.headers.get("Cookie") or ""
            jar = http.cookies.SimpleCookie()
            try:
                jar.load(cookie_hdr)
            except http.cookies.CookieError:
                pass
            sid = jar[SESSION_COOKIE].value if SESSION_COOKIE in jar else None
            session = service.get_or_create_session(sid)
            is_new = sid != session.session_id
            return session, is_new

        def _send(self, status: int, body: bytes, content_type: str, *, extra_headers: dict | None = None, set_sid: str | None = None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            if set_sid:
                self.send_header(
                    "Set-Cookie",
                    f"{SESSION_COOKIE}={set_sid}; Path=/; HttpOnly; SameSite=Lax; Max-Age=3600",
                )
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: dict, *, set_sid: str | None = None, extra_headers: dict | None = None):
            raw = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
            self._send(status, raw, "application/json; charset=utf-8", extra_headers=extra_headers, set_sid=set_sid)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            if length > 16384:
                raise ValueError("Cuerpo demasiado grande")
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Se esperaba un objeto JSON")
            return data

        def do_GET(self):
            path, _, query = self.path.partition("?")
            if path == "/":
                self.send_response(302)
                self.send_header("Location", "/demo")
                self.end_headers()
                return

            if path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return

            if path == "/health":
                try:
                    cat = service.load_catalog()
                    backend_ok = _reachable(service._sim_base(cat) + "/health")
                    wp_ok = _reachable(os.environ.get("PEAJE402_WP_INTERNAL_URL") or (cat["wp_url"] + "/"))
                    return self._json(200 if (backend_ok and wp_ok) else 503, {
                        "ok": backend_ok and wp_ok,
                        "backend_ok": backend_ok,
                        "wordpress_ok": wp_ok,
                        "environment": "simulation",
                    })
                except Exception:
                    return self._json(503, {"ok": False, "error": "catalog_unavailable"})

            if path in ("/demo", "/demo/"):
                session, is_new = self._session()
                html = TEMPLATE_PATH.read_bytes()
                return self._send(
                    200,
                    html,
                    "text/html; charset=utf-8",
                    set_sid=session.session_id if is_new else None,
                )

            if path.startswith("/demo/static/"):
                rel = path[len("/demo/static/"):]
                if "/" in rel or "\\" in rel or rel.startswith("."):
                    return self._send(404, b"Not found", "text/plain")
                target = STATIC_DIR / rel
                if not target.is_file():
                    return self._send(404, b"Not found", "text/plain")
                ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                if ctype.startswith("text/") or "javascript" in ctype or "css" in ctype:
                    ctype += "; charset=utf-8"
                return self._send(200, target.read_bytes(), ctype)

            if path == "/demo/api/session":
                session, is_new = self._session()
                try:
                    return self._json(200, service.view(session), set_sid=session.session_id if is_new else None)
                except Exception as exc:
                    return self._json(503, {"error": "demo_unavailable", "message": str(exc)})

            if path == "/demo/api/receipt":
                session, is_new = self._session()
                data = service.receipt(session)
                headers = {}
                if "download=1" in query:
                    headers["Content-Disposition"] = 'attachment; filename="recibo-peaje402-simulacion.json"'
                return self._json(200, data, set_sid=session.session_id if is_new else None, extra_headers=headers)

            return self._json(404, {"error": "not_found", "message": "Ruta desconocida"})

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            session, is_new = self._session()
            set_sid = session.session_id if is_new else None
            try:
                body = self._read_json()
                if path == "/demo/api/human-check":
                    key = str(body.get("article_key") or "A")
                    return self._json(200, service.check_human_article(session, key), set_sid=set_sid)
                if path == "/demo/api/start":
                    return self._json(
                        200,
                        service.start_mission(
                            session,
                            budget_topup=body.get("budget_topup"),
                            max_article=body.get("max_article"),
                            daily_cap=body.get("daily_cap"),
                        ),
                        set_sid=set_sid,
                    )
                if path == "/demo/api/approve":
                    return self._json(200, service.approve_and_run(session, via_webhook=True), set_sid=set_sid)
                if path == "/demo/api/approve-poll":
                    return self._json(200, service.approve_and_run(session, via_webhook=False), set_sid=set_sid)
                if path == "/demo/api/experiment/unauthorized":
                    key = str(body.get("article_key") or "A")
                    return self._json(200, service.unauthorized_agent(session, key), set_sid=set_sid)
                if path == "/demo/api/reject":
                    return self._json(200, service.reject_pending(session), set_sid=set_sid)
                if path == "/demo/api/reset":
                    fresh = service.reset_session(
                        session.session_id,
                        budget_topup=str(body.get("budget_topup") or "10.00"),
                        max_article=str(body.get("max_article") or "5.00"),
                        daily_cap=str(body.get("daily_cap") or body.get("budget_topup") or "10.00"),
                    )
                    return self._json(200, service.view(fresh), set_sid=set_sid)
                return self._json(404, {"error": "not_found", "message": "Ruta desconocida"}, set_sid=set_sid)
            except ValueError as exc:
                return self._json(400, {"error": "invalid_request", "message": str(exc)}, set_sid=set_sid)
            except Exception as exc:
                return self._json(502, {"error": "demo_error", "message": str(exc)}, set_sid=set_sid)

        def log_message(self, fmt, *args):
            if os.environ.get("PEAJE402_LOG"):
                super().log_message(fmt, *args)

    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default=os.environ.get("PEAJE402_DEMO_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PEAJE402_DEMO_PORT", "8400")))
    parser.add_argument("--catalog", default=os.environ.get("PEAJE402_CATALOG", str(ROOT / ".demo-state" / "catalog.json")))
    parser.add_argument("--sim-control-token", default=os.environ.get("PEAJE402_SIM_TOKEN", ""))
    parser.add_argument("--local-wp-admin-url", default=os.environ.get("PEAJE402_LOCAL_WP_ADMIN", "http://127.0.0.1:8401/wp-admin/admin.php?page=peaje402"))
    parser.add_argument("--sim-control-url", default=os.environ.get("PEAJE402_SIM_CONTROL_URL", ""),
                        help="URL interna del backend para /_sim/ (demo pública); por defecto la URL pública del catálogo")
    args = parser.parse_args(argv)

    if len(args.sim_control_token) < 16:
        parser.error("falta --sim-control-token (o PEAJE402_SIM_TOKEN); usa make demo, que lo genera localmente")
    service = DemoService(
        Path(args.catalog),
        args.sim_control_token,
        local_wp_admin_url=args.local_wp_admin_url,
        sim_control_url=args.sim_control_url,
    )
    server = ThreadingHTTPServer((args.host, args.port), make_handler(service))
    print(f"Peaje 402 Demo lista en http://{args.host}:{args.port}/demo (Simulación · sin movimiento de dinero)", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
