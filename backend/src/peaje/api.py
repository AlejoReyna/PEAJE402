"""Ruteo HTTP (API Gateway HTTP API, formato 2.0) hacia Service."""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import secrets
from typing import Callable

from .service import ApiError, Service, Settings

log = logging.getLogger("peaje402")
log.setLevel(logging.INFO)

Route = tuple[str, re.Pattern, Callable]
_CORR = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
_ROUTE_SAFE = re.compile(r"(req|grt|site)_[0-9a-f]{28}")


def _json(status: int, body: dict, headers: dict | None = None) -> dict:
    return {"statusCode": status, "headers": {"content-type": "application/json; charset=utf-8",
                                              "cache-control": "no-store", **(headers or {})},
            "body": json.dumps(body, ensure_ascii=False)}


def _bearer(headers: dict) -> str:
    value = headers.get("authorization", "")
    return value[7:].strip() if value.lower().startswith("bearer ") else ""


class App:
    def __init__(self, service: Service):
        self.s = service
        self.routes: list[Route] = [
            ("GET", re.compile(r"^/health$"), self.health),
            ("POST", re.compile(r"^/sites$"), self.register_site),
            ("POST", re.compile(r"^/sites/me$"), self.update_site),
            ("GET", re.compile(r"^/sites/me/stats$"), self.site_stats),
            ("GET", re.compile(r"^/sites/me/diagnostics$"), self.site_diagnostics),
            ("GET", re.compile(r"^/sites/me/review$"), self.site_review),
            ("POST", re.compile(r"^/sites/me/review/(?P<id>req_[0-9a-f]{28})/reconcile$"), self.site_reconcile),
            ("POST", re.compile(r"^/agents$"), self.create_agent),
            ("GET", re.compile(r"^/agents/me$"), self.agent_me),
            ("POST", re.compile(r"^/agents/grants$"), self.create_grant),
            ("POST", re.compile(r"^/agents/grants/(?P<id>grt_[0-9a-f]{28})/revoke$"), self.revoke_grant),
            ("POST", re.compile(r"^/agents/request$"), self.agent_request),
            ("GET", re.compile(r"^/agents/request/(?P<id>req_[0-9a-f]{28})$"), self.agent_request_status),
            ("POST", re.compile(r"^/agents/request/(?P<id>req_[0-9a-f]{28})/reconcile$"), self.agent_reconcile),
            ("POST", re.compile(r"^/agents/request/(?P<id>req_[0-9a-f]{28})/cancel$"), self.agent_cancel),
            ("POST", re.compile(r"^/webhooks/pey/(?P<site_id>site_[0-9a-f]{28})$"), self.webhook),
            ("POST", re.compile(r"^/charge$"), self.charge),
            ("POST", re.compile(r"^/unlocked$"), self.unlocked),
            ("POST", re.compile(r"^/readers/request$"), self.reader_request),
            ("GET", re.compile(r"^/readers/request/(?P<id>req_[0-9a-f]{28})$"), self.reader_request_status),
        ]

    # Entrada de Lambda --------------------------------------------------
    def __call__(self, event: dict, context=None) -> dict:
        http = event.get("requestContext", {}).get("http", {})
        method = http.get("method", event.get("httpMethod", "GET")).upper()
        path = event.get("rawPath") or event.get("path") or "/"
        headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
        raw = event.get("body") or ""
        raw_bytes = base64.b64decode(raw) if event.get("isBase64Encoded") else raw.encode()
        domain = event.get("requestContext", {}).get("domainName")
        if not self.s.settings.public_url and domain:
            # Sin dominio propio, la URL pública es la de API Gateway.
            self.s.settings.public_url = f"https://{domain}"
        corr = str(event.get("requestContext", {}).get("requestId") or "").replace("=", "")
        return self.dispatch(method, path, headers, raw_bytes, corr)

    def dispatch(self, method: str, path: str, headers: dict, raw: bytes, correlation_id: str = "") -> dict:
        corr = correlation_id if _CORR.match(correlation_id or "") else "c_" + secrets.token_hex(8)
        out = self._dispatch(method, path, headers, raw, corr)
        out.setdefault("headers", {})["x-peaje-correlation-id"] = corr
        return out

    def _dispatch(self, method: str, path: str, headers: dict, raw: bytes, corr: str) -> dict:
        if method == "OPTIONS":
            return {"statusCode": 204, "headers": {}, "body": ""}
        for m, pattern, fn in self.routes:
            match = pattern.match(path)
            if match and m == method:
                try:
                    return fn(headers=headers, raw=raw, path=path, method=method, **match.groupdict())
                except ApiError as exc:
                    return _json(exc.status, {"error": exc.code, "message": exc.message, "correlation_id": corr})
                except Exception as exc:  # pragma: no cover - log sin cuerpo ni cabeceras, 500 sin detalles
                    # Nunca registramos cuerpos ni cabeceras: pueden traer llaves, celulares o firmas.
                    log.error("error no manejado corr=%s ruta=%s %s tipo=%s", corr, method,
                              _ROUTE_SAFE.sub("…", path), type(exc).__name__)
                    return _json(500, {"error": "internal", "message": "error interno", "correlation_id": corr})
        return _json(404, {"error": "not_found", "message": "ruta desconocida"})

    @staticmethod
    def _body(raw: bytes) -> dict:
        if not raw:
            return {}
        try:
            body = json.loads(raw)
        except ValueError:
            raise ApiError(400, "invalid_json", "JSON inválido") from None
        if not isinstance(body, dict):
            raise ApiError(400, "invalid_json", "se esperaba un objeto JSON")
        return body

    # Rutas ---------------------------------------------------------------
    def health(self, **_):
        return _json(200, self.s.health())

    def register_site(self, headers, raw, **_):
        token = headers.get("x-peaje-registration-token", "")
        return _json(201, self.s.register_site(self._body(raw), token))

    def update_site(self, headers, raw, path, method, **_):
        site, secrets = self.s.authenticate_site(headers, method, path, raw)
        return _json(200, self.s.update_site_secrets(site, secrets, self._body(raw)))

    def site_stats(self, headers, raw, path, method, **_):
        site, _secrets = self.s.authenticate_site(headers, method, path, raw)
        return _json(200, self.s.site_stats(site))

    def site_diagnostics(self, headers, raw, path, method, **_):
        site, secrets = self.s.authenticate_site(headers, method, path, raw)
        return _json(200, self.s.site_diagnostics(site, secrets))

    def site_review(self, headers, raw, path, method, **_):
        site, _secrets = self.s.authenticate_site(headers, method, path, raw)
        return _json(200, self.s.review_queue(site))

    def site_reconcile(self, headers, raw, path, method, id, **_):  # noqa: A002
        site, _secrets = self.s.authenticate_site(headers, method, path, raw)
        return _json(200, self.s.site_reconcile(site, id, self._body(raw)))

    def create_agent(self, raw, **_):
        return _json(201, self.s.create_agent(self._body(raw)))

    def agent_me(self, headers, **_):
        return _json(200, self.s.agent_me(_bearer(headers)))

    def create_grant(self, headers, raw, **_):
        return _json(201, self.s.create_grant(_bearer(headers), self._body(raw)))

    def revoke_grant(self, headers, id, **_):  # noqa: A002
        return _json(200, self.s.revoke_grant(_bearer(headers), id))

    def agent_request(self, headers, raw, **_):
        return _json(202, self.s.agent_request(_bearer(headers), self._body(raw)))

    def agent_request_status(self, headers, id, **_):  # noqa: A002
        return _json(200, self.s.agent_request_status(_bearer(headers), id))

    def agent_reconcile(self, headers, id, **_):  # noqa: A002
        return _json(200, self.s.agent_request_status(_bearer(headers), id, reconcile=True))

    def agent_cancel(self, headers, id, **_):  # noqa: A002
        return _json(200, self.s.agent_cancel_request(_bearer(headers), id))

    def webhook(self, headers, raw, site_id, **_):
        return _json(200, self.s.webhook(site_id, headers, raw))

    def charge(self, headers, raw, path, method, **_):
        site, _secrets = self.s.authenticate_site(headers, method, path, raw)
        return _json(200, self.s.charge(site, self._body(raw)))

    def unlocked(self, headers, raw, path, method, **_):
        site, _secrets = self.s.authenticate_site(headers, method, path, raw)
        return _json(200, self.s.unlocked(site, self._body(raw)))

    def reader_request(self, headers, raw, path, method, **_):
        site, secrets = self.s.authenticate_site(headers, method, path, raw)
        return _json(202, self.s.reader_request(site, secrets, self._body(raw)))

    def reader_request_status(self, headers, raw, path, method, id, **_):  # noqa: A002
        site, _secrets = self.s.authenticate_site(headers, method, path, raw)
        return _json(200, self.s.reader_request_status(site, id))


def build_from_env() -> App:
    from .crypto import KmsCrypto, PlainCryptoForTests
    from .pey import MockPey, PeyHttp
    from .store import Store

    settings = Settings.from_env()
    if os.environ.get("PEY_MODE") == "mock":
        pey = MockPey()
    else:
        pey = PeyHttp(os.environ.get("PEY_API_URL", "https://api.pey.mx"))
    if os.environ.get("KMS_KEY_ID"):
        crypto = KmsCrypto(os.environ["KMS_KEY_ID"])
    elif os.environ.get("ALLOW_PLAIN_CRYPTO") == "1" and settings.is_simulation:
        crypto = PlainCryptoForTests()
    else:
        raise RuntimeError("falta KMS_KEY_ID")
    return App(Service(Store(os.environ["TABLE_NAME"]), pey, crypto, settings))


_app: App | None = None


def handler(event, context):
    global _app
    if _app is None:
        _app = build_from_env()
    return _app(event, context)
