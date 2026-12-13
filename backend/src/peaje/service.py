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
OPEN_REQUEST_STATUSES = ("INITIATING", "PENDING", "AMBIGUOUS")
CREDITABLE_STATUSES = ("INITIATING", "PENDING", "AMBIGUOUS", "EXPIRED")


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
        default_factory=lambda: {"max_article": 10_00, "max_topup": 50_00, "max_balance": 50_00, "daily_cap": 200_00}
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
    return int(acc.get("pocket", 50_00))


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
    def _push(self, *, site: dict, secrets: dict, account: dict, kind: str, amount: int,
              reader_key: str | None = None) -> tuple[dict, bool]:
        now = int(time.time())

        # 1. Revisar si ya existe una intención abierta o ambigua (recarga en otra pestaña / fallo previo).
        existing = self.store.get_active_request(account["account"], site["site_id"])
        if existing and existing["status"] in OPEN_REQUEST_STATUSES:
            if existing["status"] == "PENDING" and existing.get("transaction_id"):
                existing = self.refresh(existing)
            if existing["status"] in OPEN_REQUEST_STATUSES:
                if existing["status"] == "AMBIGUOUS" or now <= existing["expires"]:
                    return existing, True
                # Expiró una intención sin respuesta definitiva; se marca expirada y se libera.
                self.store.set_request_status(existing["request_id"], "EXPIRED", expected=OPEN_REQUEST_STATUSES)
                self.store.clear_active_request(account["account"], site["site_id"], existing["request_id"])

        # 2. Verificar topes de saldo acumulado y monto por recarga antes de disparar push.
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

        phone = account["phone"]
        if not self.store.take_push_slot(phone, _hour(now), self.settings.max_push_per_hour):
            raise ApiError(429, "too_many_pushes", "demasiados pushes a ese celular en la última hora")

        # 3. Persistir intención ANTES de llamar a pey.
        request_id = keys.new_id("req_")
        intent = {
            "request_id": request_id,
            "site_id": site["site_id"],
            "account": account["account"],
            "kind": kind,
            "amount_nominal": amount,
            "amount_charged": amount,
            "currency": "MXN",
            "status": "INITIATING",
            "created": now,
            "expires": now + PUSH_EXPIRATION_SECONDS + 60,
            "reader_key": reader_key,
            "ttl": now + 30 * 86400,
        }
        self.store.put_intent(intent)

        # 4. Solicitar el push a pey por el importe exacto en centavos (sin distorsión).
        try:
            push = self.pey.create_push(
                secrets["pey_api_key"],
                amount_cents=amount,
                phone=phone,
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
                raise ApiError(
                    502,
                    "pey_ambiguous",
                    "pey no confirmó si el push salió; no se generó otro cobro. Revisa el estado antes de reintentar.",
                ) from None
            self.store.set_request_status(request_id, "FAILED", expected="INITIATING")
            self.store.clear_active_request(account["account"], site["site_id"], request_id)
            raise ApiError(502, "pey_error", str(exc)) from None

        # 5. Vincular transactionId. Si un webhook temprano ya acreditó la intención, attach_transaction no sobrescribe PAID.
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

    def agent_request(self, key: str, body: dict) -> dict:
        acc = self._account(key, "agent")
        site, secrets = self._site(body.get("site_id", ""))
        max_topup = _agent_max_topup(acc)
        if max_topup <= 0:
            raise ApiError(400, "over_max_topup", "tu cuenta tiene límite de recarga en $0.00")
        if int(acc.get("daily_cap", 0)) <= 0:
            raise ApiError(400, "daily_cap", "tu tope diario es $0.00; no se inició ninguna recarga")
        amount = _cents(body, "amount", max_topup, max_topup, minimum=1)
        req, reused = self._push(site=site, secrets=secrets, account=acc, kind="agent", amount=amount)
        view = self._request_view(req, reused=reused)
        if reused:
            view["message"] = (
                f"Ya existe una solicitud activa ({view['request_ref']}) por ${view['amount']} "
                f"para {mask_phone(acc['phone'])}. Reanúdala o espera su confirmación."
            )
        else:
            view["message"] = f"Push CoDi por ${fmt(amount)} enviado a {mask_phone(acc['phone'])}. Apruébalo en tu app bancaria."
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

        Ante datos ausentes, ilegibles o inconsistentes nunca abona por inferencia.
        """
        if req["status"] not in CREDITABLE_STATUSES:
            return False

        # 1. Confirmación inequívoca de estado PAID
        if (status or "").upper() != "PAID":
            return False

        # 2. Transacción obligatoria y consistente con la solicitud
        if not isinstance(tx_id, str) or not tx_id.strip():
            self._mark_review(req, "missing_transaction_id")
            return False
        if req.get("transaction_id") and req["transaction_id"] != tx_id:
            self._mark_review(req, "transaction_mismatch")
            return False

        # 3. Moneda y método CoDi según contrato de pey
        if (currency or "").upper() != "MXN":
            self._mark_review(req, "invalid_currency")
            return False
        if (payment_method or "").upper() != "CODI":
            self._mark_review(req, "invalid_payment_method")
            return False
        if payable_type is not None and payable_type.upper() not in VALID_CODI_PAYABLE_TYPES:
            self._mark_review(req, "invalid_payable_type")
            return False

        # 4. Cuenta bancaria destino (si el sitio especificó bank_account_id y el proveedor lo devuelve)
        if site.get("bank_account_id") and bank_account_id and bank_account_id != site["bank_account_id"]:
            self._mark_review(req, "bank_account_mismatch")
            return False

        # 5. Vinculación de sitio, solicitud y cuenta vía externalMetadata
        meta = external_metadata or {}
        if meta:
            if meta.get("peaje_site_id") and meta["peaje_site_id"] != req["site_id"]:
                self._mark_review(req, "metadata_site_mismatch")
                return False
            if meta.get("peaje_request_id") and meta["peaje_request_id"] != req["request_id"]:
                self._mark_review(req, "metadata_request_mismatch")
                return False
            if meta.get("peaje_account_hash") and meta["peaje_account_hash"] != req["account"][:16]:
                self._mark_review(req, "metadata_account_mismatch")
                return False
        elif not req.get("transaction_id"):
            # Si todavía no teníamos transaction_id (evento temprano / ambiguo), exigimos metadatos completos.
            self._mark_review(req, "missing_metadata")
            return False

        # 6. Importe exacto en centavos enteros: ausente o ilegible NUNCA se abona.
        if not isinstance(paid_cents, int) or isinstance(paid_cents, bool) or paid_cents <= 0:
            self._mark_review(req, "missing_or_invalid_amount")
            return False
        if paid_cents != int(req["amount_charged"]):
            self.store.set_request_status(
                req["request_id"],
                "AMOUNT_MISMATCH",
                expected=CREDITABLE_STATUSES,
                extra={"review_reason": "amount_mismatch", "observed_cents": paid_cents},
            )
            self.store.clear_active_request(req["account"], req["site_id"], req["request_id"])
            return False

        # 7. Respetar tope de saldo acumulado del agente al acreditar (si aplica).
        max_balance: int | None = None
        if req["kind"] == "agent":
            acc = self.store.get_account(req["account"])
            if acc:
                max_balance = _agent_max_balance(acc)

        late = req["status"] == "EXPIRED"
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
            self._mark_review(req, "balance_cap_exceeded")
            return False
        return outcome == CreditResult.CREDITED

    def _mark_review(self, req: dict, reason: str) -> None:
        self.store.set_request_status(
            req["request_id"],
            "NEEDS_REVIEW",
            expected=CREDITABLE_STATUSES,
            extra={"review_reason": reason},
        )
        self.store.clear_active_request(req["account"], req["site_id"], req["request_id"])

    def refresh(self, req: dict, *, allow_late: bool = False) -> dict:
        """Consulta a pey como respaldo cuando el webhook no llega o la recarga venció tarde."""
        checkable = ("PENDING", "EXPIRED") if allow_late else ("PENDING",)
        if req["status"] not in checkable:
            return req
        if not req.get("transaction_id"):
            if time.time() > req["expires"] and req["status"] == "PENDING":
                self.store.set_request_status(req["request_id"], "EXPIRED", expected="PENDING")
                self.store.clear_active_request(req["account"], req["site_id"], req["request_id"])
            return self.store.get_request(req["request_id"]) or req

        site, secrets = self._site(req["site_id"])
        try:
            tx = self.pey.get_transaction(secrets["pey_api_key"], req["transaction_id"])
        except PeyError:
            tx = None

        if tx:
            tx_status = tx.status.upper()
            if tx_status == "PAID":
                self._verify_and_apply_payment(
                    req,
                    site=site,
                    tx_id=tx.id,
                    status=tx_status,
                    paid_cents=tx.amount_cents,
                    currency=tx.currency,
                    payment_method=tx.payment_method,
                    payable_type=tx.payable_type,
                    bank_account_id=tx.bank_account_id,
                    external_metadata=tx.external_metadata,
                    tracking_key=tx.tracking_key,
                    source="reconcile" if req["status"] == "EXPIRED" else "poll",
                )
            elif tx_status == "REJECTED" and req["status"] == "PENDING":
                self.store.set_request_status(req["request_id"], "REJECTED", expected="PENDING")
                self.store.clear_active_request(req["account"], req["site_id"], req["request_id"])
            elif tx_status == "EXPIRED" and req["status"] == "PENDING":
                self.store.set_request_status(req["request_id"], "EXPIRED", expected="PENDING")
                self.store.clear_active_request(req["account"], req["site_id"], req["request_id"])
            elif req["status"] == "PENDING" and time.time() > req["expires"]:
                self.store.set_request_status(req["request_id"], "EXPIRED", expected="PENDING")
                self.store.clear_active_request(req["account"], req["site_id"], req["request_id"])
        elif req["status"] == "PENDING" and time.time() > req["expires"]:
            self.store.set_request_status(req["request_id"], "EXPIRED", expected="PENDING")
            self.store.clear_active_request(req["account"], req["site_id"], req["request_id"])

        return self.store.get_request(req["request_id"]) or req

    def agent_request_status(self, key: str, request_id: str, *, reconcile: bool = False) -> dict:
        acc = self._account(key, "agent")
        req = self.store.get_request(request_id) if request_id.startswith("req_") else None
        if not req or req["account"] != acc["account"]:
            raise ApiError(404, "unknown_request", "solicitud desconocida")
        req = self.refresh(req, allow_late=reconcile)
        view = self._request_view(req)
        if req["status"] == "PAID":
            view["balance"] = fmt(self.store.get_pocket(acc["account"], req["site_id"]))
        return view

    def agent_cancel_request(self, key: str, request_id: str) -> dict:
        """Marca como rechazada/cancelada una solicitud pendiente o ambigua si aún no se pagó."""
        acc = self._account(key, "agent")
        req = self.store.get_request(request_id) if request_id.startswith("req_") else None
        if not req or req["account"] != acc["account"]:
            raise ApiError(404, "unknown_request", "solicitud desconocida")
        if req["status"] == "PENDING" and req.get("transaction_id"):
            req = self.refresh(req)
        if req["status"] in OPEN_REQUEST_STATUSES:
            self.store.set_request_status(req["request_id"], "REJECTED", expected=OPEN_REQUEST_STATUSES)
            self.store.clear_active_request(acc["account"], req["site_id"], req["request_id"])
            req = self.store.get_request(request_id) or req
        view = self._request_view(req)
        if req["status"] == "PAID":
            view["balance"] = fmt(self.store.get_pocket(acc["account"], req["site_id"]))
        return view

    # --------------------------------------------------------------- webhook
    def webhook(self, site_id: str, headers: dict, raw: bytes) -> dict:
        site, secrets = self._site(site_id)
        if not secrets.get("webhook_secret"):
            raise ApiError(401, "webhook_not_configured", "el sitio no tiene secreto de webhook")
        try:
            webhooks.verify(secrets["webhook_secret"], headers, raw)
        except webhooks.WebhookError:
            raise ApiError(401, "bad_signature", "firma de webhook inválida") from None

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

        if ev_type in ("codi.pn.payment_rejected", "codi.pn.payment_cancelled"):
            changed = self.store.set_request_status(req["request_id"], "REJECTED", expected=OPEN_REQUEST_STATUSES)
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

        event_status = str(event.get("status") or "PAID").upper()
        event_currency = str(event.get("currency") or "").upper() or None
        event_method = str(event.get("paymentMethod") or "").upper() or None
        event_payable = str(event.get("payableType") or "").upper() or None
        # Compatibilidad con eventos pey mínimos de CoDi que solo envían type + transactionId + amount:
        # exigimos explícitamente que si currency/paymentMethod no vienen en el evento, sean confirmados o coherentes.
        # Si el evento trae currency o paymentMethod inválidos, se rechaza. Si no trae currency/method,
        # para codi.*.payment_received inferimos método CoDi únicamente cuando el tipo de evento es codi.*,
        # PERO el importe, la firma, la transacción y el sitio siguen siendo obligatorios y estrictos.
        if event_method is None and ev_type.startswith("codi."):
            event_method = "CODI"
        if event_currency is None and event.get("amount") is not None:
            event_currency = "MXN"

        paid_cents = _parse_optional_cents(event.get("amount"))
        credited = self._verify_and_apply_payment(
            req,
            site=site,
            tx_id=tx if isinstance(tx, str) else None,
            status=event_status,
            paid_cents=paid_cents,
            currency=event_currency,
            payment_method=event_method,
            payable_type=event_payable,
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
            return {"ok": True, "charged": fmt(price), "balance": balance, "kind": kind}
        if result == ChargeResult.ALREADY:
            self.store.record_reread(
                site_id=site["site_id"], kind=kind, post_id=post_id, movement_id=keys.new_id("mov_"), title=title
            )
            return {"ok": True, "charged": "0.00", "balance": balance, "kind": kind, "already_paid": True}
        reason = "insufficient_pocket" if result == ChargeResult.INSUFFICIENT else "daily_cap"
        if reason == "insufficient_pocket" and balance == "0.00":
            reason = "no_pocket"
        return {
            "ok": False,
            "reason": reason,
            "balance": balance,
            "kind": kind,
            "pocket_topup": fmt(_agent_max_topup(account)),
        }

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
        amount = _cents(body, "amount", 50_00, self.settings.max_pocket_cents)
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
            "last_payment": last_payment,
            "recent": movements,
            "environment": self.settings.environment,
            "simulation": self.settings.is_simulation,
            "simulation_label": self.settings.simulation_label,
        }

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
        }
