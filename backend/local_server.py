#!/usr/bin/env python3
"""Backend local aislado de Peaje 402 (DynamoDB Local o moto, y pey simulado).

  python backend/local_server.py --port 8402

En modo local aislado simula CoDi sin mover dinero ni contactar servicios productivos.
Las rutas de control de simulación SOLO existen en este servidor local y nunca en Lambda/producción.
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-2")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "local")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "local")

import boto3  # noqa: E402

from peaje import webhooks  # noqa: E402
from peaje.api import App  # noqa: E402
from peaje.crypto import PlainCryptoForTests  # noqa: E402
from peaje.pey import MockPey  # noqa: E402
from peaje.service import Service, Settings  # noqa: E402
from peaje.store import Store  # noqa: E402

# Solo serializa el reinicio de la tabla de demo. Las peticiones normales NO usan candado: la
# exclusión (una recarga activa por cuenta+sitio, abonos idempotentes) la garantiza DynamoDB.
RESET_LOCK = threading.Lock()


def _ensure_table(client, table_name: str) -> None:
    for attempt in range(20):
        try:
            existing = client.list_tables().get("TableNames", [])
            if table_name not in existing:
                client.create_table(
                    TableName=table_name,
                    BillingMode="PAY_PER_REQUEST",
                    AttributeDefinitions=[
                        {"AttributeName": "pk", "AttributeType": "S"},
                        {"AttributeName": "sk", "AttributeType": "S"},
                    ],
                    KeySchema=[
                        {"AttributeName": "pk", "KeyType": "HASH"},
                        {"AttributeName": "sk", "KeyType": "RANGE"},
                    ],
                )
            return
        except Exception:
            if attempt == 19:
                raise
            time.sleep(0.5)


def make_app(
    public_url: str,
    *,
    registration_token: str = "",
    allow_open_registration: bool = False,
    dynamodb_endpoint: str = "",
    table_name: str = "peaje402-local",
) -> App:
    kwargs = {"endpoint_url": dynamodb_endpoint} if dynamodb_endpoint else {}
    client = boto3.client("dynamodb", **kwargs)
    _ensure_table(client, table_name)
    settings = Settings(
        public_url=public_url.rstrip("/"),
        environment="simulation",
        registration_token=registration_token,
        allow_open_registration=allow_open_registration,
    )
    return App(Service(Store(table_name, client), MockPey(), PlainCryptoForTests(), settings))


def deliver_signed_webhook(app: App, site_id: str, tx_id: str, *, event_type: str = "codi.pn.payment_received") -> dict:
    """Genera y entrega una notificación Standard Webhooks firmada a través del verificador normal."""
    _site, secrets = app.s._site(site_id)
    wh_secret = secrets.get("webhook_secret") or ""
    if not wh_secret:
        raise ValueError("el sitio no tiene webhook_secret configurado")
    payload = MockPey.webhook_payload(tx_id)
    payload["type"] = event_type
    raw = json.dumps(payload, ensure_ascii=False).encode()
    msg_id = f"msg_sim_{int(time.time() * 1000)}_{tx_id[-6:]}"
    ts = str(int(time.time()))
    sig = webhooks.sign(wh_secret, msg_id, ts, raw)
    headers = {
        "webhook-id": msg_id,
        "webhook-timestamp": ts,
        "webhook-signature": sig,
        "content-type": "application/json",
    }
    return app.dispatch("POST", f"/webhooks/pey/{site_id}", headers, raw)


def _find_tx_for_request(request_id: str) -> str | None:
    for tx, push in MockPey.pushes.items():
        if (push.get("metadata") or {}).get("peaje_request_id") == request_id:
            return tx
    return None


def handler_for(app: App, *, enable_dev_pey: bool = True, sim_control_token: str = "", reset_fn=None):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: str, headers: dict | None = None):
            data = body.encode()
            self.send_response(status)
            for k, v in (headers or {"content-type": "application/json; charset=utf-8"}).items():
                self.send_header(k, v)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _handle(self):
            length = int(self.headers.get("content-length") or 0)
            raw = self.rfile.read(length) if length else b""
            path = self.path.split("?", 1)[0]
            headers = {k.lower(): v for k, v in self.headers.items()}
            if enable_dev_pey and path.startswith("/dev/pey/"):
                return self._handle_dev_pey(path)
            if sim_control_token and path.startswith("/_sim/"):
                return self._handle_sim_control(path, headers, raw)
            out = app.dispatch(self.command, path, headers, raw)
            self._send(out["statusCode"], out["body"], out["headers"])

        def _handle_sim_control(self, path: str, headers: dict, raw: bytes):
            """Control interno autenticado para el servidor de demo local (nunca expuesto al navegador)."""
            provided = headers.get("x-peaje-sim-token", "")
            if not provided or not hmac.compare_digest(provided, sim_control_token):
                return self._send(404, '{"error":"not_found"}')
            if path == "/_sim/reset" and self.command == "POST":
                MockPey.reset()
                if reset_fn:
                    with RESET_LOCK:
                        reset_fn()
                return self._send(200, '{"ok":true}')
            m = re.match(r"^/_sim/request/(req_[0-9a-f]{28})/(approve-webhook|approve-poll|reject|expire)$", path)
            if m and self.command == "POST":
                req_id, action = m.group(1), m.group(2)
                tx = _find_tx_for_request(req_id)
                if not tx:
                    return self._send(404, '{"error":"unknown_request"}')
                push = MockPey.pushes[tx]
                site_id = (push.get("metadata") or {}).get("peaje_site_id", "")
                if action == "approve-webhook":
                    MockPey.approve(tx)
                    out = deliver_signed_webhook(app, site_id, tx)
                    return self._send(out["statusCode"], out["body"], out["headers"])
                if action == "approve-poll":
                    MockPey.approve(tx)
                    return self._send(200, json.dumps({"ok": True, "mode": "poll_only", "tx_ref": tx[:6] + "…" + tx[-4:]}))
                if action == "reject":
                    MockPey.reject(tx)
                    out = deliver_signed_webhook(app, site_id, tx, event_type="codi.pn.payment_rejected")
                    return self._send(out["statusCode"], out["body"], out["headers"])
                if action == "expire":
                    MockPey.expire(tx)
                    out = deliver_signed_webhook(app, site_id, tx, event_type="codi.pn.payment_expired")
                    return self._send(out["statusCode"], out["body"], out["headers"])
            return self._send(404, '{"error":"not_found"}')

        def _handle_dev_pey(self, path: str):
            if path == "/dev/pey/pushes" and self.command == "GET":
                sanitized = {
                    tx: {k: v for k, v in p.items() if k != "api_key"}
                    for tx, p in MockPey.pushes.items()
                }
                return self._send(200, json.dumps(sanitized))
            m = re.match(r"^/dev/pey/(approve|reject|expire|webhook)/(\w+)$", path)
            if m and self.command == "POST":
                action, tx = m.group(1), m.group(2)
                if tx not in MockPey.pushes:
                    return self._send(404, '{"error":"unknown"}')
                if action == "approve":
                    MockPey.approve(tx)
                    return self._send(200, '{"ok":true,"status":"PAID"}')
                if action == "reject":
                    MockPey.reject(tx)
                    return self._send(200, '{"ok":true,"status":"REJECTED"}')
                if action == "expire":
                    MockPey.expire(tx)
                    return self._send(200, '{"ok":true,"status":"EXPIRED"}')
                if action == "webhook":
                    MockPey.approve(tx)
                    push = MockPey.pushes[tx]
                    site_id = (push.get("metadata") or {}).get("peaje_site_id", "")
                    out = deliver_signed_webhook(app, site_id, tx)
                    return self._send(out["statusCode"], out["body"], out["headers"])
            return self._send(404, '{"error":"not_found"}')

        do_GET = do_POST = _handle

        def log_message(self, fmt, *args):  # menos ruido
            if os.environ.get("PEAJE402_LOG"):
                super().log_message(fmt, *args)

    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default=os.environ.get("PEAJE402_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PEAJE402_PORT", "8402")))
    parser.add_argument("--public-url", default=os.environ.get("PEAJE402_PUBLIC_URL", ""))
    parser.add_argument("--registration-token", default=os.environ.get("PEAJE402_REGISTRATION_TOKEN", ""))
    parser.add_argument("--allow-open-registration", action="store_true",
                        default=os.environ.get("PEAJE402_ALLOW_OPEN_REGISTRATION") == "1")
    parser.add_argument("--dynamodb-endpoint", default=os.environ.get("PEAJE402_DYNAMODB_ENDPOINT", ""))
    parser.add_argument("--table-name", default=os.environ.get("PEAJE402_TABLE_NAME", "peaje402-local"))
    parser.add_argument("--disable-dev-pey", action="store_true",
                        default=os.environ.get("PEAJE402_DISABLE_DEV_PEY") == "1")
    parser.add_argument("--sim-control-token", default=os.environ.get("PEAJE402_SIM_CONTROL_TOKEN", ""))
    args = parser.parse_args(argv)

    public_url = args.public_url or f"http://127.0.0.1:{args.port}"
    allow_open = args.allow_open_registration or (not args.registration_token and args.host == "127.0.0.1")

    def run_server():
        app = make_app(
            public_url,
            registration_token=args.registration_token,
            allow_open_registration=allow_open,
            dynamodb_endpoint=args.dynamodb_endpoint,
            table_name=args.table_name,
        )

        def reset_table():
            if args.dynamodb_endpoint:
                client = boto3.client("dynamodb", endpoint_url=args.dynamodb_endpoint)
                try:
                    client.delete_table(TableName=args.table_name)
                except Exception:
                    pass
                _ensure_table(client, args.table_name)

        server = ThreadingHTTPServer(
            (args.host, args.port),
            handler_for(
                app,
                enable_dev_pey=not args.disable_dev_pey,
                sim_control_token=args.sim_control_token,
                reset_fn=reset_table,
            ),
        )
        print(
            f"Peaje 402 local en http://{args.host}:{args.port} (Simulación · sin movimiento de dinero)",
            flush=True,
        )
        server.serve_forever()

    if args.dynamodb_endpoint:
        run_server()
    else:
        from moto import mock_aws

        with mock_aws():
            run_server()


if __name__ == "__main__":
    main()
