"""Verificación de webhooks con el estándar Standard Webhooks (lo que usa pey).

Firma: base64(HMAC-SHA256(secret, f"{id}.{timestamp}.{body}")), en el encabezado
webhook-signature como "v1,<firma>" (puede traer varias separadas por espacio).
El secreto llega como "whsec_<base64>".
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import time

TOLERANCE_SECONDS = 300


class WebhookError(Exception):
    pass


def _secret_bytes(secret: str) -> bytes:
    if secret.startswith("whsec_"):
        secret = secret[len("whsec_"):]
    try:
        return base64.b64decode(secret, validate=True)
    except Exception as exc:
        raise WebhookError("secreto de webhook inválido") from exc


def sign(secret: str, msg_id: str, timestamp: str, body: bytes) -> str:
    to_sign = f"{msg_id}.{timestamp}.".encode() + body
    digest = hmac.new(_secret_bytes(secret), to_sign, hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode()


def verify(secret: str, headers: dict[str, str], body: bytes, now: float | None = None) -> None:
    msg_id = headers.get("webhook-id", "")
    timestamp = headers.get("webhook-timestamp", "")
    signatures = headers.get("webhook-signature", "")
    if not (msg_id and timestamp and signatures):
        raise WebhookError("faltan encabezados")
    try:
        ts = int(timestamp)
    except ValueError as exc:
        raise WebhookError("timestamp inválido") from exc
    now = time.time() if now is None else now
    if abs(now - ts) > TOLERANCE_SECONDS:
        raise WebhookError("timestamp fuera de tolerancia")
    expected = sign(secret, msg_id, timestamp, body).split(",", 1)[1]
    for candidate in signatures.split(" "):
        version, _, value = candidate.partition(",")
        if version == "v1" and hmac.compare_digest(value, expected):
            return
    raise WebhookError("firma inválida")
