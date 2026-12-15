"""Lógica de Peaje 402. No sabe nada de HTTP: recibe dicts y devuelve dicts o lanza ApiError."""
from __future__ import annotations

import hmac
import json
import os
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import keys, webhooks
from .crypto import Crypto
from .money import MoneyError, fmt, to_cents
from .pey import (
    PUSH_EXPIRATION_SECONDS,
    VALID_CODI_PAYABLE_TYPES,
    Pey,
    PeyError,
    _extract_external_metadata,
    _parse_optional_cents,
)
from .store import ChargeResult, CreditResult, Store

PHONE = re.compile(r"^[0-9]{10}$")
POST_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SITE_ID = re.compile(r"^site_[0-9a-f]{28}$")
GRANT_ID = re.compile(r"^grt_[0-9a-f]{28}$")
MX = timezone(timedelta(hours=-6))  # CDMX, sin horario de verano desde 2022

SIMULATION_LABEL = "Simulación · sin movimiento de dinero"
GRANT_TTL_SECONDS = 300

# Máquina de estados de una recarga (push CoDi). Ver docs/ARQUITECTURA.md.
#   INITIATING         intención guardada; todavía no sabemos qué contestó pey
#   PENDING            pey devolvió transactionId; el banco puede aprobar hasta `expires`
#   AMBIGUOUS          no sabemos si el push salió (timeout, 5xx o la Lambda murió); nunca se reintenta solo
#   ABANDONED          el agente dejó de esperar (cancelación LOCAL); el banco aún puede aprobar hasta `expires`
#   EXPIRED            venció el plazo de aprobación sin pago confirmado (inferido por tiempo: pey solo
#                      reporta PENDING o PAID). Un pago tardío verificado se abona igual.
#   AMBIGUOUS_EXPIRED  ambigua y ya fuera de plazo: se libera la reserva y queda en la cola de revisión
#   REJECTED           un evento o consulta del proveedor dijo rechazado (no documentado por pey hoy)
#   FAILED             pey contestó un error definitivo (4xx): no hubo push
#   PAID               pago verificado y abonado exactamente una vez
#   PAID_HELD          pago verificado que no cupo en el saldo máximo: obligación pendiente, nunca se pierde
#   AMOUNT_MISMATCH    el proveedor confirmó otro importe: no se abona automáticamente, va a revisión
OPEN_REQUEST_STATUSES = ("INITIATING", "PENDING", "AMBIGUOUS", "ABANDONED")
NON_CREDITABLE_STATUSES = ("PAID", "PAID_HELD", "AMOUNT_MISMATCH")
LATE_STATUSES = ("EXPIRED", "ABANDONED", "AMBIGUOUS_EXPIRED", "REJECTED", "FAILED")
REVIEW_STATUSES = ("AMBIGUOUS", "AMBIGUOUS_EXPIRED", "PAID_HELD", "AMOUNT_MISMATCH")
_ALL_STATUSES = ("INITIATING", "PENDING", "AMBIGUOUS", "ABANDONED", "EXPIRED", "AMBIGUOUS_EXPIRED", "REJECTED",
                 "FAILED", "PAID", "PAID_HELD", "AMOUNT_MISMATCH", "NEEDS_REVIEW")
INITIATING_STALE_SECONDS = 60     # una intención INITIATING más vieja que esto pudo haber llegado a pey
AMBIGUOUS_GRACE_SECONDS = 300     # margen tras `expires` antes de liberar una reserva ambigua


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _load_ssm_param(name: str) -> str:
    if not name:
        return ""
    import boto3

    client = boto3.client("ssm")
    try:
        out = client.get_parameter(Name=name, WithDecryption=True)
        return str(out.get("Parameter", {}).get("Value") or "")
    except Exception:
        return ""


@dataclass
class Settings:
    public_url: str = ""                 # URL pública del API (para webhook_url y request_endpoint)
    environment: str = "production"      # "simulation" | "production" (nunca editable desde el navegador)
    registration_token: str = ""         # si está vacío y allow_open_registration=False, POST /sites queda cerrado
    allow_open_registration: bool = False
    max_push_per_hour: int = 3
    max_pocket_cents: int = 500_00
    max_balance_cents: int = 1000_00
    max_price_cents: int = 1000_00
    default_agent: dict = field(
        # Defaults del concurso: recarga $10, artículo hasta $5, tope diario $10, saldo máximo $10.
        default_factory=lambda: {"max_article": 5_00, "max_topup": 10_00, "max_balance": 10_00, "daily_cap": 10_00}
    )

    @property
    def is_simulation(self) -> bool:
        return self.environment == "simulation"

    @property
    def simulation_label(self) -> str:
        return SIMULATION_LABEL if self.is_simulation else ""

    @classmethod
    def from_env(cls) -> "Settings":
        env_mode = "simulation" if os.environ.get("PEY_MODE") == "mock" else "production"
        reg_token = os.environ.get("REGISTRATION_TOKEN", "")
        if not reg_token and os.environ.get("REGISTRATION_TOKEN_PARAM"):
            reg_token = _load_ssm_param(os.environ["REGISTRATION_TOKEN_PARAM"])
        return cls(
            public_url=os.environ.get("PUBLIC_URL", "").rstrip("/"),
            environment=env_mode,
            registration_token=reg_token,
            allow_open_registration=os.environ.get("ALLOW_OPEN_REGISTRATION") == "1" and env_mode == "simulation",
            max_push_per_hour=int(os.environ.get("MAX_PUSH_PER_HOUR", "3")),
        )


def today_mx(now: float | None = None) -> str:
    return datetime.fromtimestamp(now or time.time(), MX).strftime("%Y-%m-%d")


def _hour(now: float | None = None) -> str:
    return datetime.fromtimestamp(now or time.time(), timezone.utc).strftime("%Y%m%d%H")


def _text(body: dict, name: str, max_len: int, required: bool = True) -> str:
    value = body.get(name)
    if value is None or value == "":
        if required:
            raise ApiError(400, "missing_field", f"falta {name}")
        return ""
    if not isinstance(value, str) or len(value) > max_len:
        raise ApiError(400, "invalid_field", f"{name} inválido")
    return value.strip()


def _cents(body: dict, name: str, default: int | None = None, maximum: int | None = None, minimum: int = 1) -> int:
    if body.get(name) in (None, ""):
        if default is None:
            raise ApiError(400, "missing_field", f"falta {name}")
        return default
    try:
        cents = to_cents(body[name])
    except MoneyError:
        raise ApiError(400, "invalid_amount", f"{name} inválido") from None
    if cents < minimum or (maximum is not None and cents > maximum):
        raise ApiError(400, "invalid_amount", f"{name} fuera de rango")
    return cents


def _optional_cents(body: dict, name: str, maximum: int | None = None, minimum: int = 0) -> int | None:
    if name not in body or body[name] in (None, ""):
        return None
    try:
        cents = to_cents(body[name])
    except MoneyError:
        raise ApiError(400, "invalid_amount", f"{name} inválido") from None
    if cents < minimum or (maximum is not None and cents > maximum):
        raise ApiError(400, "invalid_amount", f"{name} fuera de rango")
    return cents


def _phone(body: dict) -> str:
    phone = re.sub(r"\D", "", str(body.get("phone") or ""))
    if len(phone) == 12 and phone.startswith("52"):
        phone = phone[2:]
    if not PHONE.match(phone):
        raise ApiError(400, "invalid_phone", "el celular debe tener 10 dígitos")
    return phone


def mask_phone(phone: str) -> str:
    return "******" + phone[-4:]


def _origin(url: str) -> tuple[str, str]:
    parsed = urllib.parse.urlsplit(url)
    return parsed.scheme.lower(), parsed.netloc.lower()


def _agent_max_topup(acc: dict) -> int:
    if "max_topup" in acc:
        return int(acc["max_topup"])
    return int(acc.get("pocket", 10_00))


def _agent_max_balance(acc: dict) -> int:
    if "max_balance" in acc:
        return int(acc["max_balance"])
    return _agent_max_topup(acc)


class Service:
    def __init__(self, store: Store, pey: Pey, crypto: Crypto, settings: Settings):
        self.store, self.pey, self.crypto, self.settings = store, pey, crypto, settings

    def health(self) -> dict:
        return {
            "ok": True,
            "environment": self.settings.environment,
            "simulation": self.settings.is_simulation,
            "simulation_label": self.settings.simulation_label,
            "registration_open": bool(self.settings.allow_open_registration),
        }

    # ------------------------------------------------------------------ sitios
    def register_site(self, body: dict, admin_token: str = "") -> dict:
        if not self.settings.allow_open_registration:
            expected = self.settings.registration_token
            if not expected or not admin_token or not hmac.compare_digest(admin_token, expected):
                raise ApiError(401, "registration_closed", "el registro de sitios está cerrado o requiere token válido")
        name = _text(body, "name", 120)
        url = _text(body, "url", 300)
        if not url.startswith(("https://", "http://")):
            raise ApiError(400, "invalid_field", "url inválida")
        if not self.settings.is_simulation and not url.startswith("https://"):
            raise ApiError(400, "invalid_field", "en producción la URL del sitio debe usar https://")
        pey_key = _text(body, "pey_api_key", 300)
        webhook_secret = _text(body, "webhook_secret", 200, required=False)
        if webhook_secret and not webhook_secret.startswith("whsec_"):
            raise ApiError(400, "invalid_field", "el secreto de webhook empieza con whsec_")
        bank_account_id = _text(body, "bank_account_id", 40, required=False)
        site_id = keys.new_id("site_")
        site_secret = keys.new_site_secret()
        secrets_blob = self.crypto.seal({"pey_api_key": pey_key, "site_secret": site_secret,
                                         "webhook_secret": webhook_secret})
        self.store.put_site({"site_id": site_id, "name": name, "url": url.rstrip("/"), "secrets": secrets_blob,
                             "bank_account_id": bank_account_id or None, "created": int(time.time())})
        return {
            "site_id": site_id,
            "site_secret": site_secret,
            "webhook_url": f"{self.settings.public_url}/webhooks/pey/{site_id}",
            "webhook_configured": bool(webhook_secret),
            "environment": self.settings.environment,
            "simulation": self.settings.is_simulation,
        }

    def _site(self, site_id: str) -> tuple[dict, dict]:
        if not isinstance(site_id, str) or not SITE_ID.match(site_id):
            raise ApiError(404, "unknown_site", "sitio desconocido")
        site = self.store.get_site(site_id)
        if not site:
            raise ApiError(404, "unknown_site", "sitio desconocido")
        return site, self.crypto.open(site["secrets"])

    def authenticate_site(self, headers: dict, method: str, path: str, raw: bytes) -> tuple[dict, dict]:
        site, secrets = self._site(headers.get("x-peaje-site", ""))
        if not keys.verify(secrets["site_secret"], headers.get("x-peaje-timestamp", ""), method, path, raw,
                           headers.get("x-peaje-signature", "")):
            raise ApiError(401, "bad_signature", "firma del sitio inválida")
        return site, secrets

    def update_site_secrets(self, site: dict, secrets: dict, body: dict) -> dict:
        changed = dict(secrets)
        if body.get("pey_api_key"):
            changed["pey_api_key"] = _text(body, "pey_api_key", 300)
        if "webhook_secret" in body:
            ws = _text(body, "webhook_secret", 200, required=False)
            if ws and not ws.startswith("whsec_"):
                raise ApiError(400, "invalid_field", "el secreto de webhook empieza con whsec_")
            changed["webhook_secret"] = ws
        fields = {"secrets": self.crypto.seal(changed)}
        if "bank_account_id" in body:
            fields["bank_account_id"] = _text(body, "bank_account_id", 40, required=False)
        self.store.update_site(site["site_id"], fields)
        return {"ok": True, "webhook_configured": bool(changed.get("webhook_secret"))}

    # ----------------------------------------------------------------- cuentas
    def create_agent(self, body: dict) -> dict:
        phone = _phone(body)
        d = self.settings.default_agent
        max_article = _cents(body, "max_article", d["max_article"], self.settings.max_price_cents, minimum=0)
        raw_topup_key = "max_topup" if body.get("max_topup") not in (None, "") else "pocket"
        max_topup = _cents(body, raw_topup_key, d["max_topup"], self.settings.max_pocket_cents, minimum=0)
        max_balance = _cents(
            body, "max_balance", max(max_topup, 0), self.settings.max_balance_cents, minimum=0
        )
        daily_cap = _cents(body, "daily_cap", d["daily_cap"], 10_000_00, minimum=0)
        key = keys.new_account_key("agent")
        self.store.put_account({
            "account": keys.key_hash(key),
            "kind": "agent",
            "phone": phone,
            "max_article": max_article,
            "pocket": max_topup,
            "max_topup": max_topup,
            "max_balance": max_balance,
            "daily_cap": daily_cap,
            "label": _text(body, "label", 60, required=False) or None,
            "created": int(time.time()),
        })
        return {
            "agent_key": key,
            "phone": mask_phone(phone),
            "limits": {
                "max_article": fmt(max_article),
                "pocket": fmt(max_topup),
                "max_topup": fmt(max_topup),
                "max_balance": fmt(max_balance),
                "daily_cap": fmt(daily_cap),
            },
        }

    def _account(self, key: str, kind: str | None = None) -> dict:
        found = keys.account_kind(key or "")
        if not found or (kind and found != kind):
            raise ApiError(401, "bad_key", "llave inválida")
        account = self.store.get_account(keys.key_hash(key))
        if not account:
            raise ApiError(401, "bad_key", "llave inválida")
        return account

    def agent_me(self, key: str) -> dict:
        acc = self._account(key, "agent")
        pockets = []
        for p in self.store.list_pockets(acc["account"]):
            site = self.store.get_site(p["site_id"]) or {}
            pockets.append({"site_id": p["site_id"], "site": site.get("name"), "url": site.get("url"),
                            "balance": fmt(int(p["balance"]))})
        spent = self.store.get_day_spent(acc["account"], today_mx())
        return {
            "phone": mask_phone(acc["phone"]),
            "pockets": pockets,
            "today_spent": fmt(spent),
            "environment": self.settings.environment,
            "simulation": self.settings.is_simulation,
            "limits": {
                "max_article": fmt(acc["max_article"]),
                "pocket": fmt(_agent_max_topup(acc)),
                "max_topup": fmt(_agent_max_topup(acc)),
                "max_balance": fmt(_agent_max_balance(acc)),
                "daily_cap": fmt(acc["daily_cap"]),
            },
        }

    # ---------------------------------------------- pases de alcance restringido
    def create_grant(self, key: str, body: dict) -> dict:
        """Emite un pase revocable y efímero vinculado a sitio, artículo y tope de precio.

        Así el agente nunca envía su llave maestra (pk_agent_) a un blog externo.
        """
        acc = self._account(key, "agent")
        site, _secrets = self._site(body.get("site_id", ""))
        post_id = _text(body, "post_id", 64, required=False)
        if post_id and not POST_ID.match(post_id):
            raise ApiError(400, "invalid_field", "post_id inválido")
        article_url = _text(body, "url", 400, required=False)
        if article_url:
            if not article_url.startswith(("https://", "http://")):
                raise ApiError(400, "invalid_field", "url inválida")
            if _origin(article_url) != _origin(site["url"]):
                raise ApiError(403, "origin_mismatch", "la URL no corresponde al sitio autorizado")

        requested_max = _optional_cents(body, "max_price", maximum=self.settings.max_price_cents, minimum=0)
        effective_max = acc["max_article"] if requested_max is None else min(requested_max, acc["max_article"])

        grant_id = keys.new_id("grt_")
        token = keys.new_account_key("grant")
        now = int(time.time())
        expires = now + GRANT_TTL_SECONDS
        self.store.put_grant({
            "grant_id": grant_id,
            "grant_hash": keys.key_hash(token),
            "account": acc["account"],
            "site_id": site["site_id"],
            "post_id": post_id or None,
            "max_price": effective_max,
            "revoked": False,
            "created": now,
            "expires": expires,
            "ttl": expires + 3600,
        })
        return {
            "grant_id": grant_id,
            "grant_token": token,
            "site_id": site["site_id"],
            "post_id": post_id or None,
            "max_price": fmt(effective_max),
            "balance": fmt(self.store.get_pocket(acc["account"], site["site_id"])),
            "expires_at": expires,
        }

    def revoke_grant(self, key: str, grant_id: str) -> dict:
        acc = self._account(key, "agent")
        if not GRANT_ID.match(grant_id):
            raise ApiError(404, "unknown_grant", "pase desconocido")
        revoked = self.store.revoke_grant_by_id(acc["account"], grant_id)
        if not revoked:
            raise ApiError(404, "unknown_grant", "pase desconocido")
        return {"ok": True, "grant_id": grant_id, "revoked": True}

    # ---------------------------------------------------------- recargas (push)
    def _settle_open(self, req: dict, now: float) -> dict:
        """Lleva una solicitud abierta a su estado real antes de decidir si bloquea una recarga nueva."""
        status = req["status"]
        if status == "INITIATING" and not req.get("transaction_id") and now - int(req["created"]) > INITIATING_STALE_SECONDS:
            # La Lambda pudo morir después de llamar a pey: no sabemos si el push salió.
            if self.store.set_request_status(req["request_id"], "AMBIGUOUS", expected="INITIATING",
                                             extra={"review_reason": "initiating_stale"}):
                self.store.put_review(req["site_id"], req["request_id"], status="AMBIGUOUS",
                                      reason="initiating_stale", amount=int(req["amount_charged"]), kind=req["kind"])
            req = self.store.get_request(req["request_id"]) or req
            status = req["status"]
        if status in ("PENDING", "ABANDONED") and req.get("transaction_id"):
            req = self.refresh(req)
            status = req["status"]
        if status == "ABANDONED" and now > int(req["expires"]):
            self.store.set_request_status(req["request_id"], "EXPIRED", expected="ABANDONED")
            self.store.clear_active_request(req["account"], req["site_id"], req["request_id"])
            req = self.store.get_request(req["request_id"]) or req
        elif status == "AMBIGUOUS" and now > int(req["expires"]) + AMBIGUOUS_GRACE_SECONDS:
            # El banco ya no puede aprobar ese push. Se libera la reserva; un pago tardío verificado
            # (webhook con externalMetadata o conciliación del editor) se abona igual.
            if self.store.set_request_status(req["request_id"], "AMBIGUOUS_EXPIRED", expected="AMBIGUOUS"):
                self.store.put_review(req["site_id"], req["request_id"], status="AMBIGUOUS_EXPIRED",
                                      reason=req.get("review_reason") or "ambiguous", kind=req["kind"],
                                      amount=int(req["amount_charged"]))
            self.store.clear_active_request(req["account"], req["site_id"], req["request_id"])
            req = self.store.get_request(req["request_id"]) or req
        elif status == "PENDING" and not req.get("transaction_id") and now > int(req["expires"]):
            self.store.set_request_status(req["request_id"], "EXPIRED", expected="PENDING")
            self.store.clear_active_request(req["account"], req["site_id"], req["request_id"])
            req = self.store.get_request(req["request_id"]) or req
        return req

    def _push(self, *, site: dict, secrets: dict, account: dict, kind: str, amount: int,
              reader_key: str | None = None, check_limits=None) -> tuple[dict, bool]:
        """Reserva atómica + push. Solo quien gana la reserva condicional en DynamoDB llama a pey."""
        winner = None
        for _attempt in range(4):
            now = time.time()
            ptr = self.store.get_active_pointer(account["account"], site["site_id"])
            if ptr:
                existing = self.store.get_request(ptr["request_id"])
                if existing is None:
                    self.store.clear_active_request(account["account"], site["site_id"], ptr["request_id"])
                    continue
                existing = self._settle_open(existing, now)
                if existing["status"] in OPEN_REQUEST_STATUSES:
                    return existing, True
                # Estado terminal con apuntador huérfano: se libera solo si sigue apuntando a ESA solicitud.
                self.store.clear_active_request(account["account"], site["site_id"], existing["request_id"])
                continue

            if check_limits:
                amount = check_limits()
            if kind == "agent":
                max_topup = _agent_max_topup(account)
                max_balance = _agent_max_balance(account)
                if max_topup <= 0 or amount > max_topup:
                    raise ApiError(400, "over_max_topup", f"la recarga excede tu máximo por recarga (${fmt(max_topup)})")
                current_balance = self.store.get_pocket(account["account"], site["site_id"])
                if max_balance <= 0 or current_balance + amount > max_balance:
                    raise ApiError(
                        400,
                        "over_max_balance",
                        f"la recarga superaría el saldo máximo permitido para este sitio (${fmt(max_balance)})",
                    )

            now_i = int(now)
            intent = {
                "request_id": keys.new_id("req_"),
                "site_id": site["site_id"],
                "account": account["account"],
                "kind": kind,
                "amount_nominal": amount,
                "amount_charged": amount,
                "currency": "MXN",
                "status": "INITIATING",
                "created": now_i,
                "expires": now_i + PUSH_EXPIRATION_SECONDS + 60,
                "reader_key": reader_key,
                "ttl": now_i + 30 * 86400,
            }
            if self.store.reserve_intent(intent):
                winner = intent
                break
            # Otra solicitud ganó la reserva: en la siguiente vuelta se reutiliza la suya.
        if winner is None:
            raise ApiError(409, "request_in_progress", "hay otra recarga en curso; vuelve a consultar en unos segundos")

        intent = winner
        request_id = intent["request_id"]
        if not self.store.take_push_slot(account["phone"], _hour(intent["created"]), self.settings.max_push_per_hour):
            self.store.set_request_status(request_id, "FAILED", expected="INITIATING",
                                          extra={"review_reason": "too_many_pushes"})
            self.store.clear_active_request(account["account"], site["site_id"], request_id)
            raise ApiError(429, "too_many_pushes", "demasiados pushes a ese celular en la última hora")

        try:
            push = self.pey.create_push(
                secrets["pey_api_key"],
                amount_cents=amount,
                phone=account["phone"],
                concept=f"Peaje 402 {site['name']}",
                bank_account_id=site.get("bank_account_id"),
                metadata={
                    "peaje_request_id": request_id,
                    "peaje_site_id": site["site_id"],
                    "peaje_account_hash": account["account"][:16],
                },
            )
        except PeyError as exc:
            if exc.ambiguous:
                self.store.set_request_status(
                    request_id, "AMBIGUOUS", expected="INITIATING",
                    extra={"review_reason": "pey_ambiguous_response"},
                )
                self.store.put_review(site["site_id"], request_id, status="AMBIGUOUS",
                                      reason="pey_ambiguous_response", amount=amount, kind=kind)
                raise ApiError(
                    502,
                    "pey_ambiguous",
                    "pey no confirmó si el push salió; no se generó otro cobro. Revisa el estado antes de reintentar.",
                ) from None
            self.store.set_request_status(request_id, "FAILED", expected="INITIATING")
            self.store.clear_active_request(account["account"], site["site_id"], request_id)
            raise ApiError(502, "pey_error", str(exc)) from None

        # Si un webhook temprano ya acreditó la intención, attach_transaction no sobrescribe PAID.
        self.store.attach_transaction(
            request_id, push.transaction_id, codi_id=push.codi_id, new_status="PENDING", ttl=intent["ttl"]
        )
        req = self.store.get_request(request_id) or {**intent, "transaction_id": push.transaction_id, "status": "PENDING"}
        return req, False

    def _request_view(self, req: dict, *, reused: bool = False) -> dict:
        view = {
            "request_id": req["request_id"],
            "request_ref": keys.short_ref(req["request_id"]),
            "tx_ref": keys.short_ref(req.get("transaction_id")),
            "status": req["status"],
            "site_id": req["site_id"],
            "amount": fmt(int(req["amount_nominal"])),
            "charged": fmt(int(req["amount_charged"])),
            "currency": req.get("currency", "MXN"),
            "expires_at": int(req["expires"]),
            "environment": self.settings.environment,
            "simulation": self.settings.is_simulation,
        }
        if reused:
            view["reused"] = True
        if req.get("verification_source"):
            view["verification_source"] = req["verification_source"]
        if req.get("review_reason"):
            view["review_reason"] = req["review_reason"]
        if req.get("late_reconciled"):
            view["late_reconciled"] = True
        return view

    def plan_topup(self, acc: dict, site_id: str, *, price: int | None, preferred: int | None) -> int:
        """Calcula cuánto pedir con saldo actual, precio, saldo máximo, recarga máxima y tope diario."""
        max_topup = _agent_max_topup(acc)
        max_balance = _agent_max_balance(acc)
        balance = self.store.get_pocket(acc["account"], site_id)
        room = max(0, max_balance - balance)
        ceiling = min(max_topup, room)
        if price is not None:
            if price > int(acc["max_article"]):
                raise ApiError(400, "over_max_article",
                               f"el artículo cuesta ${fmt(price)} y tu tope por artículo es ${fmt(int(acc['max_article']))}")
            spent = self.store.get_day_spent(acc["account"], today_mx())
            if spent + price > int(acc.get("daily_cap", 0)):
                raise ApiError(400, "daily_cap", "ese cobro rebasaría tu tope diario; no se inició ninguna recarga")
            need = max(0, price - balance)
            if need == 0:
                raise ApiError(409, "balance_sufficient", f"tu saldo de ${fmt(balance)} ya alcanza para este artículo")
            if need > ceiling:
                raise ApiError(
                    400, "topup_cannot_cover_price",
                    f"para pagar ${fmt(price)} hacen falta ${fmt(need)}, pero tus límites solo permiten recargar "
                    f"${fmt(ceiling)} (saldo ${fmt(balance)}, saldo máximo ${fmt(max_balance)})",
                )
            amount = min(preferred if preferred is not None else max_topup, ceiling)
            return max(amount, need)
        amount = preferred if preferred is not None else min(max_topup, room) or max_topup
        return amount

    def agent_request(self, key: str, body: dict) -> dict:
        acc = self._account(key, "agent")
        site, secrets = self._site(body.get("site_id", ""))
        max_topup = _agent_max_topup(acc)
        if max_topup <= 0:
            raise ApiError(400, "over_max_topup", "tu cuenta tiene límite de recarga en $0.00")
        if int(acc.get("daily_cap", 0)) <= 0:
            raise ApiError(400, "daily_cap", "tu tope diario es $0.00; no se inició ninguna recarga")
        price = _optional_cents(body, "price", maximum=self.settings.max_price_cents, minimum=1)
        preferred = _optional_cents(body, "amount", maximum=max_topup, minimum=1)
        if body.get("amount") not in (None, "") and preferred is None:
            raise ApiError(400, "invalid_amount", "amount inválido")

        def limits() -> int:
            return self.plan_topup(acc, site["site_id"], price=price, preferred=preferred)

        req, reused = self._push(site=site, secrets=secrets, account=acc, kind="agent", amount=0, check_limits=limits)
        view = self._request_view(req, reused=reused)
        if reused:
            view["message"] = (
                f"Ya existe una solicitud activa ({view['request_ref']}) por ${view['amount']} "
                f"para {mask_phone(acc['phone'])}. Reanúdala o espera su confirmación; no se envió otro push."
            )
        else:
            view["message"] = (
                f"Push CoDi por ${view['amount']} enviado a {mask_phone(acc['phone'])}. Apruébalo en tu app bancaria."
            )
        view["poll"] = f"{self.settings.public_url}/agents/request/{req['request_id']}"
        return view

    def _verify_and_apply_payment(
        self,
        req: dict,
        *,
        site: dict,
        tx_id: str | None,
        status: str | None,
        paid_cents: int | None,
        currency: str | None,
        payment_method: str | None,
        payable_type: str | None,
        bank_account_id: str | None,
        external_metadata: dict[str, str] | None,
        tracking_key: str | None,
        source: str,
    ) -> bool:
        """Exige confirmación inequívoca de transacción, sitio, cuenta, método e importe exacto.

        Ante datos ausentes, ilegibles o inconsistentes nunca abona por inferencia. Un evento
        defectuoso deja nota en la cola de revisión pero NO cierra la solicitud: una confirmación
        válida posterior (webhook repetido o consulta a pey) todavía puede abonarla.
        """
        if req["status"] in NON_CREDITABLE_STATUSES:
            return False

        if (status or "").upper() != "PAID":
            return False

        if not isinstance(tx_id, str) or not tx_id.strip():
            self._note_review(req, "missing_transaction_id")
            return False
        if req.get("transaction_id") and req["transaction_id"] != tx_id:
            self._note_review(req, "transaction_mismatch")
            return False

        if (currency or "").upper() != "MXN":
            self._note_review(req, "invalid_currency")
            return False
        if (payment_method or "").upper() != "CODI":
            self._note_review(req, "invalid_payment_method")
            return False
        if payable_type is not None and payable_type.upper() not in VALID_CODI_PAYABLE_TYPES:
            self._note_review(req, "invalid_payable_type")
            return False

        if site.get("bank_account_id") and bank_account_id and bank_account_id != site["bank_account_id"]:
            self._note_review(req, "bank_account_mismatch")
            return False

        meta = external_metadata or {}
        if meta:
            if meta.get("peaje_site_id") and meta["peaje_site_id"] != req["site_id"]:
                self._note_review(req, "metadata_site_mismatch")
                return False
            if meta.get("peaje_request_id") and meta["peaje_request_id"] != req["request_id"]:
                self._note_review(req, "metadata_request_mismatch")
                return False
            if meta.get("peaje_account_hash") and meta["peaje_account_hash"] != req["account"][:16]:
                self._note_review(req, "metadata_account_mismatch")
                return False
        elif not req.get("transaction_id"):
            self._note_review(req, "missing_metadata")
            return False

        if not isinstance(paid_cents, int) or isinstance(paid_cents, bool) or paid_cents <= 0:
            self._note_review(req, "missing_or_invalid_amount")
            return False
        if paid_cents != int(req["amount_charged"]):
            if self.store.set_request_status(
                req["request_id"],
                "AMOUNT_MISMATCH",
                expected=tuple(s for s in _ALL_STATUSES if s not in NON_CREDITABLE_STATUSES),
                extra={"review_reason": "amount_mismatch", "observed_cents": paid_cents, "transaction_id": tx_id},
            ):
                self.store.put_review(req["site_id"], req["request_id"], status="AMOUNT_MISMATCH",
                                      reason="amount_mismatch", amount=int(req["amount_charged"]),
                                      observed=paid_cents, kind=req["kind"])
            self.store.clear_active_request(req["account"], req["site_id"], req["request_id"])
            return False

        max_balance: int | None = None
        if req["kind"] == "agent":
            acc = self.store.get_account(req["account"])
            if acc:
                max_balance = _agent_max_balance(acc)

        late = req["status"] in LATE_STATUSES
        outcome = self.store.credit(
            req,
            keys.new_id("mov_"),
            transaction_id=tx_id,
            paid_cents=paid_cents,
            source=source,
            tx_ref=keys.short_ref(tx_id),
            tracking_ref=keys.short_ref(tracking_key),
            late=late,
            max_balance=max_balance,
        )
        if outcome == CreditResult.BALANCE_CAP:
            # El dinero ya se recibió: queda como obligación pendiente, nunca desaparece.
            self.store.hold_payment(req, keys.new_id("mov_"), transaction_id=tx_id, paid_cents=paid_cents,
                                    source=source, tx_ref=keys.short_ref(tx_id),
                                    tracking_ref=keys.short_ref(tracking_key), late=late)
            return False
        return outcome == CreditResult.CREDITED

    def _note_review(self, req: dict, reason: str) -> None:
        """Deja constancia auditable sin cerrar la solicitud (una confirmación válida aún puede abonarla)."""
        self.store.set_request_status(req["request_id"], req["status"], expected=req["status"],
                                      extra={"review_reason": reason, "review_at": int(time.time())})
        self.store.put_review(req["site_id"], req["request_id"], status=req["status"], reason=reason,
                              amount=int(req["amount_charged"]), kind=req["kind"])

    def _release_held(self, account: dict, site_id: str) -> int:
        """Abona pagos retenidos cuando ya caben en el saldo máximo. Devuelve cuántos se liberaron."""
        released = 0
        max_balance = _agent_max_balance(account) if account.get("kind") == "agent" else None
        for held in self.store.held_for(account["account"], site_id):
            if self.store.release_held(account["account"], held, keys.new_id("mov_"), max_balance):
                released += 1
        return released

    def refresh(self, req: dict, *, allow_late: bool = False) -> dict:
        """Consulta a pey como respaldo cuando el webhook no llega o la recarga venció tarde."""
        checkable = ("PENDING", "ABANDONED", "AMBIGUOUS")
        if allow_late:
            checkable += ("EXPIRED", "AMBIGUOUS_EXPIRED", "REJECTED")
        if req["status"] not in checkable:
            return req
        now = time.time()
        if not req.get("transaction_id"):
            if now > req["expires"] and req["status"] == "PENDING":
                self.store.set_request_status(req["request_id"], "EXPIRED", expected="PENDING")
                self.store.clear_active_request(req["account"], req["site_id"], req["request_id"])
            return self.store.get_request(req["request_id"]) or req

        site, secrets = self._site(req["site_id"])
        try:
            tx = self.pey.get_transaction(secrets["pey_api_key"], req["transaction_id"])
        except PeyError:
            tx = None

        if tx and tx.status.upper() == "PAID":
            self._verify_and_apply_payment(
                req,
                site=site,
                tx_id=tx.id,
                status="PAID",
                paid_cents=tx.amount_cents,
                currency=tx.currency,
                payment_method=tx.payment_method,
                payable_type=tx.payable_type,
                bank_account_id=tx.bank_account_id,
                external_metadata=tx.external_metadata,
                tracking_key=tx.tracking_key,
                source="reconcile" if req["status"] in LATE_STATUSES else "poll",
            )
        elif tx and tx.status.upper() == "REJECTED" and req["status"] in ("PENDING", "ABANDONED"):
            self.store.set_request_status(req["request_id"], "REJECTED", expected=("PENDING", "ABANDONED"),
                                          extra={"verification_source": "provider"})
            self.store.clear_active_request(req["account"], req["site_id"], req["request_id"])
        elif tx and tx.status.upper() == "EXPIRED" and req["status"] in ("PENDING", "ABANDONED"):
            self.store.set_request_status(req["request_id"], "EXPIRED", expected=("PENDING", "ABANDONED"))
            self.store.clear_active_request(req["account"], req["site_id"], req["request_id"])
        elif req["status"] == "PENDING" and now > req["expires"]:
            # pey solo reporta PENDING o PAID: el vencimiento se infiere por tiempo.
            self.store.set_request_status(req["request_id"], "EXPIRED", expected="PENDING")
            self.store.clear_active_request(req["account"], req["site_id"], req["request_id"])

        return self.store.get_request(req["request_id"]) or req

    def agent_request_status(self, key: str, request_id: str, *, reconcile: bool = False) -> dict:
        acc = self._account(key, "agent")
        req = self.store.get_request(request_id) if request_id.startswith("req_") else None
        if not req or req["account"] != acc["account"]:
            raise ApiError(404, "unknown_request", "solicitud desconocida")
        req = self.refresh(req, allow_late=reconcile)
        if req["status"] == "PAID_HELD":
            self._release_held(acc, req["site_id"])
            req = self.store.get_request(request_id) or req
        view = self._request_view(req)
        if req["status"] in ("PAID", "PAID_HELD"):
            view["balance"] = fmt(self.store.get_pocket(acc["account"], req["site_id"]))
        return view

    def agent_cancel_request(self, key: str, request_id: str) -> dict:
        """El agente deja de esperar. Es un abandono LOCAL: pey no ofrece cancelar un push.

        La reserva se mantiene hasta que el push vence en el banco para no enviar un segundo push
        que el dueño del celular podría aprobar junto con el primero. Si aun así aprueba el primero,
        el pago verificado se abona.
        """
        acc = self._account(key, "agent")
        req = self.store.get_request(request_id) if request_id.startswith("req_") else None
        if not req or req["account"] != acc["account"]:
            raise ApiError(404, "unknown_request", "solicitud desconocida")
        if req["status"] == "PENDING" and req.get("transaction_id"):
            req = self.refresh(req)
        if req["status"] in ("INITIATING", "PENDING"):
            self.store.set_request_status(req["request_id"], "ABANDONED", expected=("INITIATING", "PENDING"),
                                          extra={"abandoned_at": int(time.time())})
            req = self.store.get_request(request_id) or req
        view = self._request_view(req)
        if req["status"] == "ABANDONED":
            view["message"] = ("Dejamos de esperar este push. Si lo apruebas en tu banco antes de que venza, "
                               "el pago se abona; mientras tanto no enviaremos otro.")
        if req["status"] == "PAID":
            view["balance"] = fmt(self.store.get_pocket(acc["account"], req["site_id"]))
        return view

    # ------------------------------------------------------ cola de revisión
    def review_queue(self, site: dict) -> dict:
        items = []
        for r in self.store.list_review(site["site_id"]):
            req = self.store.get_request(r["request_id"]) or {}
            items.append({
                "request_id": r["request_id"],
                "request_ref": keys.short_ref(r["request_id"]),
                "tx_ref": keys.short_ref(req.get("transaction_id")),
                "status": req.get("status", r.get("status")),
                "reason": req.get("review_reason") or r.get("reason"),
                "amount": fmt(int(r.get("amount", req.get("amount_charged", 0)) or 0)),
                "observed": fmt(int(r["observed"])) if r.get("observed") is not None else None,
                "kind": r.get("kind"),
                "at": int(r.get("at", 0)),
            })
        items.sort(key=lambda i: i["at"], reverse=True)
        return {"items": items, "count": len(items), "environment": self.settings.environment,
                "simulation": self.settings.is_simulation}

    def site_reconcile(self, site: dict, request_id: str, body: dict) -> dict:
        """Procedimiento del editor para dinero recibido pero no abonado.

        Vuelve a consultar a pey. Si la solicitud era ambigua y el editor encontró el transactionId en
        su tablero de pey, puede indicarlo: se vincula y se verifica contra GET /transaction/{id}.
        Nada se abona sin que pey confirme PAID, importe exacto, MXN y CoDi.
        """
        req = self.store.get_request(request_id) if request_id.startswith("req_") else None
        if not req or req["site_id"] != site["site_id"]:
            raise ApiError(404, "unknown_request", "solicitud desconocida")
        tx_id = _text(body, "transaction_id", 40, required=False)
        if tx_id:
            if not tx_id.isalnum():
                raise ApiError(400, "invalid_field", "transaction_id inválido")
            if req.get("transaction_id") and req["transaction_id"] != tx_id:
                raise ApiError(409, "transaction_mismatch", "la solicitud ya está ligada a otra transacción")
            if not req.get("transaction_id"):
                if self.store.request_for_transaction(tx_id):
                    raise ApiError(409, "transaction_in_use", "esa transacción ya está ligada a otra solicitud")
                self.store.attach_transaction(request_id, tx_id, new_status="", ttl=int(req["ttl"]))
                self.store.set_request_status(request_id, req["status"], expected=req["status"],
                                              extra={"transaction_id": tx_id})
                req = self.store.get_request(request_id) or req
        req = self.refresh(req, allow_late=True)
        if req["status"] == "PAID_HELD":
            acc = self.store.get_account(req["account"])
            if acc:
                self._release_held(acc, req["site_id"])
                req = self.store.get_request(request_id) or req
        return self._request_view(req)

    # --------------------------------------------------------------- webhook
    def webhook(self, site_id: str, headers: dict, raw: bytes) -> dict:
        site, secrets = self._site(site_id)
        if not secrets.get("webhook_secret"):
            raise ApiError(401, "webhook_not_configured", "el sitio no tiene secreto de webhook")
        try:
            webhooks.verify(secrets["webhook_secret"], headers, raw)
        except webhooks.WebhookError:
            raise ApiError(401, "bad_signature", "firma de webhook inválida") from None
        # Solo una firma válida cuenta como "verificado" en el panel (distinto de "configurado").
        self.store.note_stats(site["site_id"], last_webhook_at=int(time.time()))

        try:
            event = json.loads(raw)
        except ValueError:
            raise ApiError(400, "invalid_json", "cuerpo inválido") from None
        if not isinstance(event, dict):
            raise ApiError(400, "invalid_json", "cuerpo inválido")

        ev_type = str(event.get("type") or "")
        tx = event.get("transactionId")
        meta = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
        ext_meta = _extract_external_metadata(meta)

        # Resolver solicitud por transactionId o, en evento temprano / respuesta ambigua, por externalMetadata.
        req = self.store.request_for_transaction(tx) if isinstance(tx, str) and tx else None
        if req is None and ext_meta.get("peaje_request_id") and ext_meta.get("peaje_site_id") == site["site_id"]:
            candidate = self.store.get_request(ext_meta["peaje_request_id"])
            if candidate and candidate["site_id"] == site["site_id"]:
                req = candidate
                if isinstance(tx, str) and tx:
                    self.store.attach_transaction(
                        req["request_id"], tx, new_status="", ttl=int(req["ttl"])
                    )

        if not req or req["site_id"] != site["site_id"]:
            return {"ok": True, "ignored": True}

        # pey hoy solo documenta codi.pn.payment_received para push. Aceptamos rechazos/vencimientos si algún
        # día llegan, pero nunca impiden abonar un pago verificado después.
        if ev_type in ("codi.pn.payment_rejected", "codi.pn.payment_cancelled"):
            changed = self.store.set_request_status(req["request_id"], "REJECTED", expected=OPEN_REQUEST_STATUSES,
                                                    extra={"verification_source": "webhook"})
            if changed:
                self.store.clear_active_request(req["account"], req["site_id"], req["request_id"])
            return {"ok": True, "credited": False, "status": "REJECTED" if changed else req["status"]}

        if ev_type == "codi.pn.payment_expired":
            changed = self.store.set_request_status(req["request_id"], "EXPIRED", expected=OPEN_REQUEST_STATUSES)
            if changed:
                self.store.clear_active_request(req["account"], req["site_id"], req["request_id"])
            return {"ok": True, "credited": False, "status": "EXPIRED" if changed else req["status"]}

        if ev_type not in ("codi.pn.payment_received", "codi.qr.payment_received"):
            return {"ok": True, "ignored": True}

        # Importe del evento: ausente es distinto de ilegible (p. ej. 10.001). Ilegible nunca se abona.
        event_amount_present = event.get("amount") is not None
        event_cents = _parse_optional_cents(event.get("amount"))
        if event_amount_present and event_cents is None:
            self._note_review(req, "invalid_event_amount")
            updated = self.store.get_request(req["request_id"]) or req
            return {"ok": True, "credited": False, "status": updated["status"]}

        tx_id = tx if isinstance(tx, str) and tx else None
        # Confirmación independiente: GET /transaction/{id} con la llave del sitio.
        api_tx = None
        if tx_id:
            try:
                api_tx = self.pey.get_transaction(secrets["pey_api_key"], tx_id)
            except PeyError:
                api_tx = None

        if api_tx is not None:
            if api_tx.status.upper() != "PAID":
                # El evento llegó antes de que la consulta lo refleje: no abonamos todavía. El sondeo o
                # el reintento del webhook lo completarán.
                return {"ok": True, "credited": False, "status": req["status"], "pending_confirmation": True}
            if event_cents is not None and api_tx.amount_cents is not None and event_cents != api_tx.amount_cents:
                self._note_review(req, "event_amount_differs_from_api")
                updated = self.store.get_request(req["request_id"]) or req
                return {"ok": True, "credited": False, "status": updated["status"]}
            credited = self._verify_and_apply_payment(
                req,
                site=site,
                tx_id=api_tx.id or tx_id,
                status="PAID",
                paid_cents=api_tx.amount_cents,
                currency=api_tx.currency or "MXN",
                payment_method=api_tx.payment_method or ("CODI" if ev_type.startswith("codi.") else None),
                payable_type=api_tx.payable_type,
                bank_account_id=api_tx.bank_account_id or (str(event.get("bankAccountId")) if event.get("bankAccountId") else None),
                external_metadata=ext_meta or api_tx.external_metadata,
                tracking_key=str(meta.get("trackingKey")) if meta.get("trackingKey") else api_tx.tracking_key,
                source="webhook+api",
            )
        else:
            # Sin consulta disponible: el evento firmado (Standard Webhooks) con la forma oficial de pey.
            # El tipo codi.*.payment_received implica CoDi; un evento con importe implica MXN. Importe,
            # firma, transacción y sitio siguen siendo obligatorios y estrictos.
            event_status = str(event.get("status") or "PAID").upper()
            event_currency = str(event.get("currency") or "").upper() or None
            event_method = str(event.get("paymentMethod") or "").upper() or None
            if event_method is None and ev_type.startswith("codi."):
                event_method = "CODI"
            if event_currency is None and event_cents is not None:
                event_currency = "MXN"
            credited = self._verify_and_apply_payment(
                req,
                site=site,
                tx_id=tx_id,
                status=event_status,
                paid_cents=event_cents,
                currency=event_currency,
                payment_method=event_method,
                payable_type=str(event.get("payableType") or "").upper() or None,
                bank_account_id=str(event.get("bankAccountId")) if event.get("bankAccountId") else None,
                external_metadata=ext_meta,
                tracking_key=str(meta.get("trackingKey")) if meta.get("trackingKey") else None,
                source="webhook",
            )
        updated = self.store.get_request(req["request_id"]) or req
        return {"ok": True, "credited": credited, "status": updated["status"]}

    # ----------------------------------------------------------------- cobro
    def _resolve_charge_identity(self, site: dict, key: str, post_id: str) -> tuple[dict | None, str | None, int | None, str | None]:
        """Devuelve (account, kind, grant_max_price, error_reason)."""
        kind = keys.account_kind(key or "")
        if not kind:
            return None, None, None, "no_key"
        if kind == "grant":
            grant = self.store.get_grant(keys.key_hash(key))
            if not grant:
                return None, None, None, "bad_key"
            if grant.get("revoked"):
                return None, None, None, "grant_revoked"
            if time.time() > int(grant["expires"]):
                return None, None, None, "grant_expired"
            if grant["site_id"] != site["site_id"]:
                return None, None, None, "grant_scope_mismatch"
            if grant.get("post_id") and grant["post_id"] != post_id:
                return None, None, None, "grant_scope_mismatch"
            account = self.store.get_account(grant["account"])
            if not account:
                return None, None, None, "bad_key"
            return account, "agent", int(grant["max_price"]), None
        if kind == "agent" and not self.settings.is_simulation:
            # En producción la llave maestra del agente nunca debe llegar a un blog: solo pases pk_grant_.
            return None, None, None, "master_key_not_allowed"
        account = self.store.get_account(keys.key_hash(key))
        if not account:
            return None, None, None, "bad_key"
        return account, kind, None, None

    def charge(self, site: dict, body: dict) -> dict:
        post_id = str(body.get("post_id", ""))
        if not POST_ID.match(post_id):
            raise ApiError(400, "invalid_field", "post_id inválido")
        price = _cents(body, "price", maximum=self.settings.max_price_cents)
        max_price = _optional_cents(body, "max_price", maximum=self.settings.max_price_cents, minimum=0)

        account, kind, grant_max_price, err = self._resolve_charge_identity(site, body.get("account_key", ""), post_id)
        if err or not account or not kind:
            return {"ok": False, "reason": err or "bad_key"}

        title = str(body.get("title", ""))[:120]

        # Relectura siempre es gratis (incluso con saldo $0 o tope diario agotado).
        if self.store.is_unlocked(site["site_id"], account["account"], post_id):
            self.store.record_reread(
                site_id=site["site_id"], kind=kind, post_id=post_id, movement_id=keys.new_id("mov_"), title=title
            )
            balance = fmt(self.store.get_pocket(account["account"], site["site_id"]))
            return {"ok": True, "charged": "0.00", "balance": balance, "kind": kind, "already_paid": True}

        if kind == "agent" and price > int(account["max_article"]):
            return {"ok": False, "reason": "over_max_article", "max_article": fmt(int(account["max_article"]))}
        if grant_max_price is not None and price > grant_max_price:
            return {"ok": False, "reason": "over_max_price", "max_price": fmt(grant_max_price)}
        if max_price is not None and price > max_price:
            return {"ok": False, "reason": "over_max_price", "max_price": fmt(max_price)}

        result = self.store.charge(
            site_id=site["site_id"],
            account=account["account"],
            kind=kind,
            post_id=post_id,
            price=price,
            daily_cap=int(account["daily_cap"]) if kind == "agent" and account.get("daily_cap") is not None else None,
            day=today_mx(),
            movement_id=keys.new_id("mov_"),
            title=title,
        )
        balance = fmt(self.store.get_pocket(account["account"], site["site_id"]))
        if result == ChargeResult.CHARGED:
            if self._release_held(account, site["site_id"]):
                balance = fmt(self.store.get_pocket(account["account"], site["site_id"]))
            return {"ok": True, "charged": fmt(price), "balance": balance, "kind": kind}
        if result == ChargeResult.ALREADY:
            self.store.record_reread(
                site_id=site["site_id"], kind=kind, post_id=post_id, movement_id=keys.new_id("mov_"), title=title
            )
            return {"ok": True, "charged": "0.00", "balance": balance, "kind": kind, "already_paid": True}
        reason = "insufficient_pocket" if result == ChargeResult.INSUFFICIENT else "daily_cap"
        if reason == "insufficient_pocket" and balance == "0.00":
            reason = "no_pocket"
        out = {"ok": False, "reason": reason, "balance": balance, "kind": kind}
        if kind == "agent" and reason != "daily_cap":
            try:
                out["pocket_topup"] = fmt(self.plan_topup(account, site["site_id"], price=price, preferred=None))
            except ApiError as exc:
                out["pocket_topup"] = "0.00"
                out["topup_blocked"] = exc.code
        elif kind == "agent":
            out["pocket_topup"] = "0.00"
        return out

    def unlocked(self, site: dict, body: dict) -> dict:
        key = body.get("account_key", "")
        if not keys.account_kind(key or ""):
            return {"unlocked": False}
        account = self.store.get_account(keys.key_hash(key))
        post_id = str(body.get("post_id", ""))
        if not account or not POST_ID.match(post_id):
            return {"unlocked": False}
        return {"unlocked": self.store.is_unlocked(site["site_id"], account["account"], post_id),
                "balance": fmt(self.store.get_pocket(account["account"], site["site_id"]))}

    # ------------------------------------------------------- lectores (personas)
    def reader_request(self, site: dict, secrets: dict, body: dict) -> dict:
        """El lector deja su celular en el blog; el plugin pide el push en su nombre."""
        phone = _phone(body)
        amount = _cents(body, "amount", 10_00, self.settings.max_pocket_cents)
        key = keys.new_account_key("reader")
        account = {"account": keys.key_hash(key), "kind": "reader", "phone": phone, "pocket": amount,
                   "created": int(time.time())}
        self.store.put_account(account)
        req, reused = self._push(site=site, secrets=secrets, account=account, kind="reader", amount=amount, reader_key=key)
        view = self._request_view(req, reused=reused)
        view["message"] = f"Te mandamos un push CoDi por ${fmt(amount)} a {mask_phone(phone)}."
        return view

    def reader_request_status(self, site: dict, request_id: str) -> dict:
        req = self.store.get_request(request_id) if request_id.startswith("req_") else None
        if not req or req["site_id"] != site["site_id"] or req["kind"] != "reader":
            raise ApiError(404, "unknown_request", "solicitud desconocida")
        req = self.refresh(req)
        view = self._request_view(req)
        if req["status"] == "PAID":
            key = self.store.claim_reader_key(request_id)
            if key:
                view["reader_key"] = key  # solo una vez; el plugin la guarda en una cookie HttpOnly
        return view

    # ----------------------------------------------------------------- panel
    def site_stats(self, site: dict) -> dict:
        s = self.store.stats(site["site_id"])
        topup_cents = int(s.get("topup_cents", 0))
        agent_cents = int(s.get("agent_cents", 0))
        reader_cents = int(s.get("reader_cents", 0))
        held_cents = int(s.get("held_cents", 0))
        pending_cents = max(0, int(s.get("pending_balance_cents", topup_cents - agent_cents - reader_cents)))
        movements = [
            {
                "type": m["type"],
                "kind": m["kind"],
                "amount": fmt(int(m["amount"])),
                "post_id": m.get("post_id"),
                "title": m.get("title"),
                "ref": m.get("ref"),
                "source": m.get("source"),
                "late": bool(m.get("late", False)),
                "at": int(m["at"]),
            }
            for m in self.store.recent_movements(site["site_id"], 20)
        ]
        last_payment = None
        if s.get("last_payment_at"):
            last_payment = {
                "at": int(s["last_payment_at"]),
                "ref": s.get("last_payment_ref") or "",
                "source": s.get("last_payment_source") or "",
            }
        return {
            "agents": {
                "total": fmt(agent_cents),
                "charges": int(s.get("agent_charges", 0)),
                "rereads": int(s.get("agent_rereads", 0)),
            },
            "readers": {
                "total": fmt(reader_cents),
                "charges": int(s.get("reader_charges", 0)),
                "rereads": int(s.get("reader_rereads", 0)),
            },
            "topups": {"total": fmt(topup_cents), "count": int(s.get("topups", 0))},
            "pending_balance": fmt(pending_cents),
            # Dinero CoDi recibido = abonado a bolsillos + retenido por saldo máximo (obligación pendiente).
            "codi_received": fmt(topup_cents + held_cents),
            "consumed": fmt(agent_cents + reader_cents),
            "held": {"total": fmt(held_cents), "count": int(s.get("held_count", 0))},
            "review_count": len(self.store.list_review(site["site_id"])),
            "last_payment": last_payment,
            "top_articles": [
                {"post_id": str(r["sk"]).split("#", 1)[1], "title": r.get("title") or "",
                 "total": fmt(int(r.get("cents", 0))), "charges": int(r.get("charges", 0)),
                 "rereads": int(r.get("rereads", 0))}
                for r in self.store.top_articles(site["site_id"], 5)
            ],
            "periods": self._periods(site["site_id"]),
            "recent": movements,
            "environment": self.settings.environment,
            "simulation": self.settings.is_simulation,
            "simulation_label": self.settings.simulation_label,
        }

    def _periods(self, site_id: str, days: int = 7) -> dict:
        """Últimos `days` días contra los `days` anteriores (día calendario CDMX)."""
        now = time.time()
        today = today_mx(now)
        start_cur = today_mx(now - (days - 1) * 86400)
        start_prev = today_mx(now - (2 * days - 1) * 86400)
        rows = self.store.daily(site_id, start_prev)

        def total(lo: str, hi: str) -> dict:
            sel = [r for r in rows if lo <= str(r["sk"])[5:] <= hi]
            return {
                "codi_received": fmt(sum(int(r.get("topup_cents", 0)) for r in sel)),
                "consumed": fmt(sum(int(r.get("cents", 0)) for r in sel)),
                "charges": sum(int(r.get("charges", 0)) for r in sel),
                "rereads": sum(int(r.get("rereads", 0)) for r in sel),
            }

        end_prev = today_mx(now - days * 86400)
        return {"days": days, "current": total(start_cur, today), "previous": total(start_prev, end_prev)}

    def site_diagnostics(self, site: dict, secrets: dict) -> dict:
        s = self.store.stats(site["site_id"])
        last_payment = None
        if s.get("last_payment_at"):
            last_payment = {
                "at": int(s["last_payment_at"]),
                "ref": s.get("last_payment_ref") or "",
                "source": s.get("last_payment_source") or "",
            }
        return {
            "ok": True,
            "site_id": site["site_id"],
            "site_name": site.get("name"),
            "site_url": site.get("url"),
            "environment": self.settings.environment,
            "simulation": self.settings.is_simulation,
            "simulation_label": self.settings.simulation_label,
            "webhook_configured": bool(secrets.get("webhook_secret")),
            "bank_account_configured": bool(site.get("bank_account_id")),
            "last_payment": last_payment,
            "last_webhook_verified_at": int(s["last_webhook_at"]) if s.get("last_webhook_at") else None,
            "last_request": ({"status": s["last_request_status"], "at": int(s.get("last_request_at", 0))}
                             if s.get("last_request_status") else None),
            "review_count": len(self.store.list_review(site["site_id"])),
        }
