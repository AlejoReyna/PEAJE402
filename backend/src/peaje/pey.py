"""Cliente de pey (https://api.pey.mx) para cobros CoDi por push y consulta de transacciones.

Cada sitio usa su propia llave, así que el dinero cae en la CLABE de ese dueño.
PEY_MODE=mock usa un pey falso en memoria (pruebas y servidor local); nunca cobra dinero real.
"""
from __future__ import annotations

import json
import secrets
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Protocol

from .money import MoneyError, to_cents, to_pey_amount

DEFAULT_API_URL = "https://api.pey.mx"
PUSH_EXPIRATION_SECONDS = 360  # mínimo que acepta pey
VALID_CODI_PAYABLE_TYPES = ("API_CODI_PN", "API_CODI_QR")


class PeyError(Exception):
    def __init__(self, message: str, *, ambiguous: bool = False, status_code: int | None = None):
        super().__init__(message)
        self.ambiguous = ambiguous
        self.status_code = status_code


@dataclass
class PushResult:
    transaction_id: str
    codi_id: str | None = None


@dataclass
class Transaction:
    id: str
    status: str  # PENDING | PAID | REJECTED | EXPIRED
    amount_cents: int | None
    currency: str | None = None
    payment_method: str | None = None
    payable_type: str | None = None
    date_paid: int | None = None
    bank_account_id: str | None = None
    tracking_key: str | None = None
    external_metadata: dict[str, str] = field(default_factory=dict)


class Pey(Protocol):
    def create_push(self, api_key: str, *, amount_cents: int, phone: str, concept: str,
                    metadata: dict[str, str], bank_account_id: str | None) -> PushResult: ...

    def get_transaction(self, api_key: str, transaction_id: str) -> Transaction: ...


def _concept(text: str) -> str:
    return text[:40]


def _extract_external_metadata(metadata: object) -> dict[str, str]:
    if not isinstance(metadata, dict):
        return {}
    ext = metadata.get("externalMetadata")
    if isinstance(ext, dict):
        return {str(k): str(v) for k, v in ext.items() if v is not None}
    return {}


def _parse_optional_cents(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        cents = to_cents(value)
    except MoneyError:
        return None
    return cents if cents > 0 else None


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
            raise PeyError(f"pey respondió {exc.code}", ambiguous=exc.code >= 500, status_code=exc.code) from None
        except (urllib.error.URLError, TimeoutError) as exc:
            raise PeyError("pey no respondió", ambiguous=True) from exc
        except json.JSONDecodeError as exc:
            raise PeyError("respuesta inválida de pey", ambiguous=True) from exc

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
            raise PeyError("pey no devolvió transactionId", ambiguous=True)
        return PushResult(transaction_id=tx, codi_id=body.get("codiId"))

    def get_transaction(self, api_key, transaction_id):
        if not isinstance(transaction_id, str) or not transaction_id.isalnum():
            raise PeyError("transactionId inválido")
        body = self._call(api_key, "GET", f"/transaction/{transaction_id}")
        meta = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}
        date_paid = body.get("datePaid")
        return Transaction(
            id=str(body.get("id", "")),
            status=str(body.get("status", "PENDING")).upper(),
            amount_cents=_parse_optional_cents(body.get("amount")),
            currency=str(body.get("currency")).upper() if body.get("currency") is not None else None,
            payment_method=str(body.get("paymentMethod")).upper() if body.get("paymentMethod") is not None else None,
            payable_type=str(body.get("payableType")).upper() if body.get("payableType") is not None else None,
            date_paid=int(date_paid) if isinstance(date_paid, int) and not isinstance(date_paid, bool) else None,
            bank_account_id=str(body.get("bankAccountId")) if body.get("bankAccountId") else None,
            tracking_key=str(meta.get("trackingKey")) if meta.get("trackingKey") else None,
            external_metadata=_extract_external_metadata(meta),
        )


class MockPey:
    """pey simulado en memoria. Nunca contacta servicios productivos ni mueve dinero."""

    _lock = threading.Lock()
    pushes: dict[str, dict] = {}

    def create_push(self, api_key, *, amount_cents, phone, concept, metadata, bank_account_id):
        if not api_key:
            raise PeyError("pey respondió 401", status_code=401)
        tx = "01MOCK" + secrets.token_hex(10).upper()
        now = int(time.time())
        with self._lock:
            self.pushes[tx] = {
                "transaction_id": tx,
                "amount_cents": amount_cents,
                "currency": "MXN",
                "payment_method": "CODI",
                "payable_type": "API_CODI_PN",
                "phone": phone,
                "concept": _concept(concept),
                "metadata": {str(k): str(v) for k, v in metadata.items()},
                "status": "PENDING",
                "api_key": api_key,
                "bank_account_id": bank_account_id,
                "date_created": now,
                "date_paid": None,
                "tracking_key": None,
            }
        return PushResult(transaction_id=tx, codi_id="9" * 20)

    def get_transaction(self, api_key, transaction_id):
        with self._lock:
            push = self.pushes.get(transaction_id)
            snap = dict(push) if push is not None else None
        if snap is None or snap["api_key"] != api_key:
            raise PeyError("pey respondió 404", status_code=404)
        return Transaction(
            id=snap.get("tx_id_override", transaction_id),
            status=snap["status"],
            amount_cents=snap["amount_cents"],
            currency=snap.get("currency"),
            payment_method=snap.get("payment_method"),
            payable_type=snap.get("payable_type"),
            date_paid=snap.get("date_paid"),
            bank_account_id=snap.get("bank_account_id"),
            tracking_key=snap.get("tracking_key"),
            external_metadata=dict(snap.get("metadata") or {}),
        )

    @classmethod
    def approve(cls, transaction_id: str, *, amount_cents: int | None = None) -> dict:
        """Simula que el dueño del celular aprobó el push en su app bancaria."""
        with cls._lock:
            push = cls.pushes[transaction_id]
            if amount_cents is not None:
                push["amount_cents"] = amount_cents
            push["status"] = "PAID"
            push["date_paid"] = int(time.time())
            push["tracking_key"] = "SIM" + secrets.token_hex(6).upper()
            return dict(push)

    @classmethod
    def reject(cls, transaction_id: str) -> dict:
        """Simula que el dueño del celular rechazó el push."""
        with cls._lock:
            push = cls.pushes[transaction_id]
            push["status"] = "REJECTED"
            return dict(push)

    @classmethod
    def expire(cls, transaction_id: str) -> dict:
        """Simula que el push venció sin aprobación."""
        with cls._lock:
            push = cls.pushes[transaction_id]
            push["status"] = "EXPIRED"
            return dict(push)

    @classmethod
    def webhook_payload(cls, transaction_id: str) -> dict:
        """Construye un evento codi.pn.payment_received conforme al contrato de pey."""
        with cls._lock:
            push = dict(cls.pushes[transaction_id])
        return {
            "type": "codi.pn.payment_received",
            "transactionId": transaction_id,
            "status": push["status"],
            "amount": to_pey_amount(push["amount_cents"]) if isinstance(push["amount_cents"], int) else push["amount_cents"],
            "currency": push.get("currency", "MXN"),
            "paymentMethod": push.get("payment_method", "CODI"),
            "payableType": push.get("payable_type", "API_CODI_PN"),
            "bankAccountId": push.get("bank_account_id"),
            "datePaid": push.get("date_paid") or int(time.time()),
            "metadata": {
                "trackingKey": push.get("tracking_key") or "SIM000000",
                "externalMetadata": dict(push.get("metadata") or {}),
            },
        }

    @classmethod
    def reset(cls) -> None:
        with cls._lock:
            cls.pushes.clear()
