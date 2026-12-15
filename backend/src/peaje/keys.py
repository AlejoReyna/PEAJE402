"""Llaves, identificadores, pases de alcance restringido y firmas HMAC."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time

AGENT_PREFIX = "pk_agent_"
GRANT_PREFIX = "pk_grant_"
READER_PREFIX = "pk_reader_"
SITE_SECRET_PREFIX = "ss_"
SIGNATURE_TOLERANCE_SECONDS = 300


def new_id(prefix: str) -> str:
    # Ordenable por tiempo (milisegundos en hex) y con 64 bits aleatorios.
    return f"{prefix}{int(time.time() * 1000):012x}{secrets.token_hex(8)}"


def new_account_key(kind: str) -> str:
    if kind == "agent":
        prefix = AGENT_PREFIX
    elif kind == "grant":
        prefix = GRANT_PREFIX
    else:
        prefix = READER_PREFIX
    return prefix + secrets.token_urlsafe(24)


def new_site_secret() -> str:
    return SITE_SECRET_PREFIX + secrets.token_urlsafe(32)


def key_hash(key: str) -> str:
    """Solo guardamos el hash de la llave de cuenta o pase, nunca la llave."""
    return hashlib.sha256(key.encode()).hexdigest()


def account_kind(key: str) -> str | None:
    if not isinstance(key, str):
        return None
    if key.startswith(AGENT_PREFIX) and len(key) > len(AGENT_PREFIX) + 16:
        return "agent"
    if key.startswith(GRANT_PREFIX) and len(key) > len(GRANT_PREFIX) + 16:
        return "grant"
    if key.startswith(READER_PREFIX) and len(key) > len(READER_PREFIX) + 16:
        return "reader"
    return None


def short_ref(value: str | None) -> str:
    """Referencia sanitizada y abreviada para auditoría, panel y recibos."""
    if not value or not isinstance(value, str):
        return ""
    clean = "".join(ch for ch in value if ch.isalnum() or ch in ("_", "-"))
    if len(clean) <= 12:
        return clean
    return f"{clean[:6]}…{clean[-4:]}"


def sign(secret: str, timestamp: str, method: str, path: str, body: bytes) -> str:
    """Firma que manda el plugin: HMAC-SHA256 de "ts.METHOD.path.body" en hex."""
    message = b".".join([timestamp.encode(), method.upper().encode(), path.encode(), body])
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def verify(secret: str, timestamp: str, method: str, path: str, body: bytes, signature: str,
           now: float | None = None) -> bool:
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    now = time.time() if now is None else now
    if abs(now - ts) > SIGNATURE_TOLERANCE_SECONDS:
        return False
    expected = sign(secret, timestamp, method, path, body)
    return hmac.compare_digest(expected, signature or "")
