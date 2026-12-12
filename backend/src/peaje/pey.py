"""Cliente de pey (https://api.pey.mx) para cobros CoDi por push y consulta de transacciones.

Cada sitio usa su propia llave, así que el dinero cae en la CLABE de ese dueño.
PEY_MODE=mock usa un pey falso en memoria (pruebas y servidor local); nunca cobra.
"""
from __future__ import annotations

import json
import secrets
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Protocol

from .money import to_pey_amount

DEFAULT_API_URL = "https://api.pey.mx"
PUSH_EXPIRATION_SECONDS = 360  # mínimo que acepta pey


class PeyError(Exception):
    pass


@dataclass
class PushResult:
    transaction_id: str
    codi_id: str | None = None


@dataclass
class Transaction:
    id: str
    status: str  # PENDING | PAID
    amount_cents: int | None


class Pey(Protocol):
    def create_push(self, api_key: str, *, amount_cents: int, phone: str, concept: str,
                    metadata: dict[str, str], bank_account_id: str | None) -> PushResult: ...

    def get_transaction(self, api_key: str, transaction_id: str) -> Transaction: ...


def _concept(text: str) -> str:
    return text[:40]


class PeyHttp:
    def __init__(self, base_url: str = DEFAULT_API_URL, timeout: float = 9.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _call(self, api_key: str, method: str, path: str, payload: dict | None = None) -> dict:
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(self.base_url + path, data=data, method=method)
        req.add_header("Authorization", "Bearer " + api_key)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310 - URL fija
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            # No copiamos el cuerpo: puede traer datos del proveedor. Solo el código.
            raise PeyError(f"pey respondió {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise PeyError("pey no respondió") from exc

    def create_push(self, api_key, *, amount_cents, phone, concept, metadata, bank_account_id):
        payload = {
            "amount": to_pey_amount(amount_cents),
            "phoneNumber": phone,
            "concept": _concept(concept),
            "expiration": PUSH_EXPIRATION_SECONDS,
            "metadata": metadata,
        }
        if bank_account_id:
            payload["bankAccountId"] = bank_account_id
        body = self._call(api_key, "POST", "/codi/pn", payload)
        tx = body.get("transactionId")
        if not isinstance(tx, str) or not tx:
            raise PeyError("pey no devolvió transactionId")
        return PushResult(transaction_id=tx, codi_id=body.get("codiId"))

    def get_transaction(self, api_key, transaction_id):
        if not transaction_id.isalnum():
            raise PeyError("transactionId inválido")
        body = self._call(api_key, "GET", f"/transaction/{transaction_id}")
        amount = body.get("amount")
        cents = round(float(amount) * 100) if isinstance(amount, (int, float)) else None
        return Transaction(id=str(body.get("id", transaction_id)), status=str(body.get("status", "PENDING")),
                           amount_cents=cents)


class MockPey:
    """pey falso. Guarda los pushes en memoria y deja marcarlos como pagados."""

    _lock = threading.Lock()
    pushes: dict[str, dict] = {}

    def create_push(self, api_key, *, amount_cents, phone, concept, metadata, bank_account_id):
        if not api_key:
            raise PeyError("pey respondió 401")
        tx = "01MOCK" + secrets.token_hex(10).upper()
        with self._lock:
            self.pushes[tx] = {"amount_cents": amount_cents, "phone": phone, "concept": _concept(concept),
                               "metadata": dict(metadata), "status": "PENDING", "api_key": api_key,
                               "bank_account_id": bank_account_id}
        return PushResult(transaction_id=tx, codi_id="9" * 20)

    def get_transaction(self, api_key, transaction_id):
        with self._lock:
            push = self.pushes.get(transaction_id)
        if push is None or push["api_key"] != api_key:
            raise PeyError("pey respondió 404")
        return Transaction(id=transaction_id, status=push["status"], amount_cents=push["amount_cents"])

    @classmethod
    def approve(cls, transaction_id: str) -> dict:
        """Simula que el dueño del celular aprobó el push en su app bancaria."""
        with cls._lock:
            push = cls.pushes[transaction_id]
            push["status"] = "PAID"
            return dict(push)

    @classmethod
    def reset(cls) -> None:
        with cls._lock:
            cls.pushes.clear()
