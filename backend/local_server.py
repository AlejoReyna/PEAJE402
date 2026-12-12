#!/usr/bin/env python3
"""Backend de Peaje 402 en tu máquina, sin AWS ni pey: DynamoDB emulado con moto y pey falso.

  pip install -r requirements-dev.txt
  python local_server.py --port 8402

Rutas extra solo de este servidor:
  GET  /dev/pey/pushes              pushes "enviados"
  POST /dev/pey/approve/{tx}        simula que el dueño del celular aprobó el push
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-2")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "local")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "local")

import boto3  # noqa: E402
from moto import mock_aws  # noqa: E402

from peaje.api import App  # noqa: E402
from peaje.crypto import PlainCryptoForTests  # noqa: E402
from peaje.pey import MockPey  # noqa: E402
from peaje.service import Service, Settings  # noqa: E402
from peaje.store import Store  # noqa: E402

LOCK = threading.Lock()  # moto no es seguro entre hilos


def make_app(public_url: str, demo_cent_mode: bool) -> App:
    client = boto3.client("dynamodb")
    client.create_table(TableName="peaje402", BillingMode="PAY_PER_REQUEST",
                        AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"},
                                              {"AttributeName": "sk", "AttributeType": "S"}],
                        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"},
                                   {"AttributeName": "sk", "KeyType": "RANGE"}])
    settings = Settings(public_url=public_url, demo_cent_mode=demo_cent_mode)
    return App(Service(Store("peaje402", client), MockPey(), PlainCryptoForTests(), settings))


def handler_for(app: App):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: str, headers: dict | None = None):
            data = body.encode()
            self.send_response(status)
            for k, v in (headers or {"content-type": "application/json"}).items():
                self.send_header(k, v)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _handle(self):
            length = int(self.headers.get("content-length") or 0)
            raw = self.rfile.read(length) if length else b""
            path = self.path.split("?", 1)[0]
            if path == "/dev/pey/pushes":
                return self._send(200, json.dumps({tx: {k: v for k, v in p.items() if k != "api_key"}
                                                   for tx, p in MockPey.pushes.items()}))
            m = re.match(r"^/dev/pey/approve/(\w+)$", path)
            if m and self.command == "POST":
                if m.group(1) not in MockPey.pushes:
                    return self._send(404, '{"error":"unknown"}')
                MockPey.approve(m.group(1))
                return self._send(200, '{"ok":true}')
            with LOCK:
                out = app.dispatch(self.command, path, {k.lower(): v for k, v in self.headers.items()}, raw)
            self._send(out["statusCode"], out["body"], out["headers"])

        do_GET = do_POST = _handle

        def log_message(self, fmt, *args):  # menos ruido
            if os.environ.get("PEAJE402_LOG"):
                super().log_message(fmt, *args)

    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8402)
    parser.add_argument("--demo-cent-mode", action="store_true")
    args = parser.parse_args(argv)
    with mock_aws():
        app = make_app(f"http://127.0.0.1:{args.port}", args.demo_cent_mode)
        server = ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(app))
        print(f"Peaje 402 local en http://127.0.0.1:{args.port} (pey falso, DynamoDB emulado)", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
