"""Lógica de Peaje 402. No sabe nada de HTTP: recibe dicts y devuelve (status, dict)."""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import keys, webhooks
from .crypto import Crypto
from .money import MoneyError, fmt, to_cents
from .pey import PUSH_EXPIRATION_SECONDS, Pey, PeyError
from .store import ChargeResult, Store

PHONE = re.compile(r"^[0-9]{10}$")
POST_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SITE_ID = re.compile(r"^site_[0-9a-f]{28}$")
MX = timezone(timedelta(hours=-6))  # CDMX, sin horario de verano desde 2022


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


@dataclass
class Settings:
    public_url: str = ""                 # URL pública del API (para webhook_url y request_endpoint)
    demo_cent_mode: bool = False         # cobra $0.01, abona el monto nominal
    registration_token: str = ""         # si se define, POST /sites lo exige
    max_push_per_hour: int = 3
    max_pocket_cents: int = 500_00
    max_price_cents: int = 1000_00
    default_agent: dict = field(default_factory=lambda: {"max_article": 10_00, "pocket": 50_00, "daily_cap": 200_00})

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(public_url=os.environ.get("PUBLIC_URL", "").rstrip("/"),
                   demo_cent_mode=os.environ.get("DEMO_CENT_MODE") == "1",
                   registration_token=os.environ.get("REGISTRATION_TOKEN", ""),
                   max_push_per_hour=int(os.environ.get("MAX_PUSH_PER_HOUR", "3")))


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


def _phone(body: dict) -> str:
    phone = re.sub(r"\D", "", str(body.get("phone") or ""))
    if len(phone) == 12 and phone.startswith("52"):
        phone = phone[2:]
    if not PHONE.match(phone):
        raise ApiError(400, "invalid_phone", "el celular debe tener 10 dígitos")
    return phone


def mask_phone(phone: str) -> str:
    return "******" + phone[-4:]


class Service:
    def __init__(self, store: Store, pey: Pey, crypto: Crypto, settings: Settings):
        self.store, self.pey, self.crypto, self.settings = store, pey, crypto, settings

    # ------------------------------------------------------------------ sitios
    def register_site(self, body: dict, admin_token: str = "") -> dict:
        if self.settings.registration_token and admin_token != self.settings.registration_token:
            raise ApiError(401, "registration_closed", "el registro de sitios necesita token")
        name = _text(body, "name", 120)
        url = _text(body, "url", 300)
        if not url.startswith(("https://", "http://")):
            raise ApiError(400, "invalid_field", "url inválida")
        pey_key = _text(body, "pey_api_key", 300)
        webhook_secret = _text(body, "webhook_secret", 200, required=False)
        if webhook_secret and not webhook_secret.startswith("whsec_"):
            raise ApiError(400, "invalid_field", "el secreto de webhook empieza con whsec_")
        bank_account_id = _text(body, "bank_account_id", 40, required=False)
        site_id = keys.new_id("site_")
        site_secret = keys.new_site_secret()
        secrets_blob = self.crypto.seal({"pey_api_key": pey_key, "site_secret": site_secret,
                                         "webhook_secret": webhook_secret})
        self.store.put_site({"site_id": site_id, "name": name, "url": url, "secrets": secrets_blob,
                             "bank_account_id": bank_account_id or None, "created": int(time.time())})
        return {"site_id": site_id, "site_secret": site_secret,
                "webhook_url": f"{self.settings.public_url}/webhooks/pey/{site_id}",
                "webhook_configured": bool(webhook_secret)}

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
        max_article = _cents(body, "max_article", d["max_article"], self.settings.max_price_cents)
        pocket = _cents(body, "pocket", d["pocket"], self.settings.max_pocket_cents)
        daily_cap = _cents(body, "daily_cap", d["daily_cap"], 10_000_00)
        key = keys.new_account_key("agent")
        self.store.put_account({"account": keys.key_hash(key), "kind": "agent", "phone": phone,
                                "max_article": max_article, "pocket": pocket, "daily_cap": daily_cap,
                                "label": _text(body, "label", 60, required=False) or None,
                                "created": int(time.time())})
        return {"agent_key": key, "phone": mask_phone(phone), "limits": {
            "max_article": fmt(max_article), "pocket": fmt(pocket), "daily_cap": fmt(daily_cap)}}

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
        return {"phone": mask_phone(acc["phone"]), "pockets": pockets, "today_spent": fmt(spent),
                "limits": {"max_article": fmt(acc["max_article"]), "pocket": fmt(acc["pocket"]),
                           "daily_cap": fmt(acc["daily_cap"])}}

    # ---------------------------------------------------------- recargas (push)
    def _push(self, *, site: dict, secrets: dict, account: dict, kind: str, amount: int,
              reader_key: str | None = None) -> dict:
        phone = account["phone"]
        if not self.store.take_push_slot(phone, _hour(), self.settings.max_push_per_hour):
            raise ApiError(429, "too_many_pushes", "demasiados pushes a ese celular en la última hora")
        charged = 1 if self.settings.demo_cent_mode else amount
        request_id = keys.new_id("req_")
        try:
            push = self.pey.create_push(
                secrets["pey_api_key"], amount_cents=charged, phone=phone,
                concept=f"Peaje 402 {site['name']}", bank_account_id=site.get("bank_account_id"),
                metadata={"peaje_request_id": request_id, "peaje_site_id": site["site_id"]})
        except PeyError as exc:
            raise ApiError(502, "pey_error", str(exc)) from None
        now = int(time.time())
        req = {"request_id": request_id, "transaction_id": push.transaction_id, "site_id": site["site_id"],
               "account": account["account"], "kind": kind, "amount_nominal": amount, "amount_charged": charged,
               "status": "PENDING", "created": now, "expires": now + PUSH_EXPIRATION_SECONDS + 60,
               "reader_key": reader_key, "ttl": now + 30 * 86400}
        self.store.put_request(req)
        return req

    def _request_view(self, req: dict) -> dict:
        return {"request_id": req["request_id"], "status": req["status"], "site_id": req["site_id"],
                "amount": fmt(req["amount_nominal"]), "charged": fmt(req["amount_charged"]),
                "expires_at": req["expires"]}

    def agent_request(self, key: str, body: dict) -> dict:
        acc = self._account(key, "agent")
        site, secrets = self._site(body.get("site_id", ""))
        amount = _cents(body, "amount", acc["pocket"], acc["pocket"])
        req = self._push(site=site, secrets=secrets, account=acc, kind="agent", amount=amount)
        view = self._request_view(req)
        view["message"] = f"Push CoDi por ${fmt(amount)} enviado a {mask_phone(acc['phone'])}. Apruébalo en tu app bancaria."
        view["poll"] = f"{self.settings.public_url}/agents/request/{req['request_id']}"
        return view

    def refresh(self, req: dict) -> dict:
        """Si sigue pendiente, pregunta a pey (respaldo por si el webhook no llega)."""
        if req["status"] != "PENDING":
            return req
        site, secrets = self._site(req["site_id"])
        try:
            tx = self.pey.get_transaction(secrets["pey_api_key"], req["transaction_id"])
        except PeyError:
            tx = None
        if tx and tx.status == "PAID":
            self._apply_payment(req, tx.amount_cents)
        elif time.time() > req["expires"]:
            self.store.set_request_status(req["request_id"], "EXPIRED")
        return self.store.get_request(req["request_id"]) or req

    def _apply_payment(self, req: dict, paid_cents: int | None) -> bool:
        if paid_cents is not None and paid_cents != req["amount_charged"]:
            # Monto distinto al pedido: no abonamos y lo marcamos para revisión manual.
            self.store.set_request_status(req["request_id"], "AMOUNT_MISMATCH")
            return False
        return self.store.credit(req, keys.new_id("mov_"))

    def agent_request_status(self, key: str, request_id: str) -> dict:
        acc = self._account(key, "agent")
        req = self.store.get_request(request_id) if request_id.startswith("req_") else None
        if not req or req["account"] != acc["account"]:
            raise ApiError(404, "unknown_request", "solicitud desconocida")
        req = self.refresh(req)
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
        import json

        try:
            event = json.loads(raw)
        except ValueError:
            raise ApiError(400, "invalid_json", "cuerpo inválido") from None
        if event.get("type") not in ("codi.pn.payment_received", "codi.qr.payment_received"):
            return {"ok": True, "ignored": True}
        tx = event.get("transactionId")
        req = self.store.request_for_transaction(tx) if isinstance(tx, str) and tx else None
        if not req or req["site_id"] != site["site_id"]:
            return {"ok": True, "ignored": True}
        try:
            paid = to_cents(event.get("amount"))
        except MoneyError:
            paid = None
        credited = self._apply_payment(req, paid) if req["status"] == "PENDING" else False
        return {"ok": True, "credited": credited}

    # ----------------------------------------------------------------- cobro
    def charge(self, site: dict, body: dict) -> dict:
        key = body.get("account_key", "")
        kind = keys.account_kind(key or "")
        if not kind:
            return {"ok": False, "reason": "no_key"}
        account = self.store.get_account(keys.key_hash(key))
        if not account:
            return {"ok": False, "reason": "bad_key"}
        post_id = str(body.get("post_id", ""))
        if not POST_ID.match(post_id):
            raise ApiError(400, "invalid_field", "post_id inválido")
        price = _cents(body, "price", maximum=self.settings.max_price_cents)
        max_price = _cents(body, "max_price", default=0, minimum=0)
        if kind == "agent" and price > account["max_article"]:
            return {"ok": False, "reason": "over_max_article", "max_article": fmt(account["max_article"])}
        if max_price and price > max_price:
            return {"ok": False, "reason": "over_max_price"}
        result = self.store.charge(site_id=site["site_id"], account=account["account"], kind=kind, post_id=post_id,
                                   price=price, daily_cap=account.get("daily_cap") if kind == "agent" else None,
                                   day=today_mx(), movement_id=keys.new_id("mov_"),
                                   title=str(body.get("title", ""))[:120])
        balance = fmt(self.store.get_pocket(account["account"], site["site_id"]))
        if result == ChargeResult.CHARGED:
            return {"ok": True, "charged": fmt(price), "balance": balance, "kind": kind}
        if result == ChargeResult.ALREADY:
            return {"ok": True, "charged": "0.00", "balance": balance, "kind": kind, "already_paid": True}
        reason = "insufficient_pocket" if result == ChargeResult.INSUFFICIENT else "daily_cap"
        if reason == "insufficient_pocket" and balance == "0.00":
            reason = "no_pocket"
        return {"ok": False, "reason": reason, "balance": balance, "kind": kind,
                "pocket_topup": fmt(account.get("pocket", 50_00))}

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
        req = self._push(site=site, secrets=secrets, account=account, kind="reader", amount=amount, reader_key=key)
        view = self._request_view(req)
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
        movements = [{"type": m["type"], "kind": m["kind"], "amount": fmt(int(m["amount"])),
                      "post_id": m.get("post_id"), "title": m.get("title"), "at": int(m["at"])}
                     for m in self.store.recent_movements(site["site_id"], 15)]
        return {"agents": {"total": fmt(int(s.get("agent_cents", 0))), "charges": int(s.get("agent_charges", 0))},
                "readers": {"total": fmt(int(s.get("reader_cents", 0))), "charges": int(s.get("reader_charges", 0))},
                "topups": {"total": fmt(int(s.get("topup_cents", 0))), "count": int(s.get("topups", 0))},
                "recent": movements, "demo_cent_mode": self.settings.demo_cent_mode}
