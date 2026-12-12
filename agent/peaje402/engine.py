"""Motor de pago: maneja el 402, el bolsillo por sitio, los topes y el reintento.

Uso:
    from peaje402 import get
    print(get("https://blog.ejemplo.mx/articulo").text)
"""
from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Callable

from .config import Config, NotConfigured, load_config

SCHEME = "codi-prepaid"
USER_AGENT = "Peaje402-Agent/0.1 (+https://github.com/AlejoReyna/peaje-402)"
MAX_REDIRECTS = 5


class PeajeError(Exception):
    """Algo que el agente no puede resolver solo. El mensaje sirve para mostrarlo tal cual."""


class PriceTooHigh(PeajeError):
    pass


class ApprovalTimeout(PeajeError):
    pass


@dataclass
class Result:
    url: str
    status: int
    text: str
    content_type: str = ""
    charged: str = "0.00"
    balance: str = ""
    topped_up: bool = False
    paid: bool = False

    def summary(self) -> str:
        if not self.paid:
            return "Gratis (el sitio no cobra este artículo)."
        if self.charged in ("0.00", "0"):
            return f"Ya lo habías pagado; releerlo es gratis. Saldo en este sitio: ${self.balance}."
        extra = " después de recargar el bolsillo" if self.topped_up else ""
        return f"Cobrado ${self.charged} MXN{extra}. Saldo en este sitio: ${self.balance}."


def cents(value) -> int:
    try:
        d = Decimal(str(value))
    except InvalidOperation:
        raise PeajeError(f"monto inválido: {value!r}") from None
    if d < 0 or d != d.quantize(Decimal("0.01")):
        raise PeajeError(f"monto inválido: {value!r}")
    return int(d * 100)


def fmt(c: int) -> str:
    return f"{c // 100}.{c % 100:02d}"


@dataclass
class _Response:
    status: int
    headers: dict
    body: bytes
    url: str

    def json(self) -> dict:
        try:
            data = json.loads(self.body or b"{}")
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # seguimos redirecciones a mano
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _http(method: str, url: str, headers: dict, body: bytes | None = None, timeout: float = 20) -> _Response:
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        req = urllib.request.Request(current, data=body, method=method, headers=headers)
        try:
            with _opener.open(req, timeout=timeout) as r:
                return _Response(r.status, {k.lower(): v for k, v in r.headers.items()}, r.read(), current)
        except urllib.error.HTTPError as e:
            resp = _Response(e.code, {k.lower(): v for k, v in e.headers.items()}, e.read(), current)
            if e.code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                nxt = urllib.parse.urljoin(current, resp.headers["location"])
                if urllib.parse.urlsplit(nxt).netloc != urllib.parse.urlsplit(current).netloc:
                    headers = {k: v for k, v in headers.items() if k.lower() != "authorization"}
                current = nxt
                continue
            return resp
        except urllib.error.URLError as e:
            raise PeajeError(f"No pude conectar con {urllib.parse.urlsplit(current).netloc}: {e.reason}") from None
    raise PeajeError("Demasiadas redirecciones")


def parse_payment_required(resp: _Response) -> dict | None:
    """Saca la opción codi-prepaid del 402 (del cuerpo o del encabezado PAYMENT-REQUIRED)."""
    data = resp.json()
    if not data.get("accepts") and resp.headers.get("payment-required"):
        try:
            data = json.loads(base64.b64decode(resp.headers["payment-required"]))
        except ValueError:
            data = {}
    for option in data.get("accepts") or []:
        if isinstance(option, dict) and option.get("scheme") == SCHEME and option.get("asset") == "MXN":
            return {**option, "error": data.get("error", ""), "resource": data.get("resource", {})}
    return None


class Peaje:
    def __init__(self, config: Config | None = None, on_wait: Callable[[str], None] | None = None,
                 approval_timeout: float = 420, poll_every: float = 3.0):
        self.config = config or load_config()
        self.on_wait = on_wait or (lambda msg: None)
        self.approval_timeout = approval_timeout
        self.poll_every = poll_every

    # ------------------------------------------------------------------ API
    def get(self, url: str, max_price: str | None = None, accept: str = "text/markdown") -> Result:
        if not url.startswith(("https://", "http://")):
            raise PeajeError("La URL debe empezar con https://")
        limit = min(cents(max_price), cents(self.config.max_article)) if max_price else cents(self.config.max_article)
        resp = self._fetch(url, limit, accept)
        if resp.status != 402:
            return self._result(resp)

        option = parse_payment_required(resp)
        if not option:
            raise PeajeError("El sitio pide pago, pero no acepta Peaje 402 (CoDi). No pagué nada.")
        price = cents(option.get("amount", "0"))
        extra = option.get("extra") or {}
        reason = extra.get("reason", "payment_required")
        if price > limit or reason in ("over_max_price", "over_max_article"):
            raise PriceTooHigh(f"El artículo cuesta ${fmt(price)} MXN y tu tope por artículo es ${fmt(limit)}. No pagué nada.")
        if reason == "daily_cap":
            raise PeajeError("Llegaste a tu tope diario de Peaje 402. Súbelo con: peaje402 init ... --tope-dia")
        if reason == "bad_key":
            raise PeajeError("Este sitio no reconoce tu llave de agente. ¿Usa otro backend de Peaje 402?")

        self._topup(option, price)
        resp = self._fetch(url, limit, accept)
        if resp.status == 402:
            again = parse_payment_required(resp) or {}
            raise PeajeError("Recargué el bolsillo, pero el sitio sigue pidiendo pago: "
                             + str((again.get("extra") or {}).get("reason", "sin razón")))
        result = self._result(resp)
        result.topped_up = True
        return result

    def balance(self) -> dict:
        resp = _http("GET", self._api("/agents/me"), self._auth({"Accept": "application/json"}))
        if resp.status != 200:
            raise PeajeError(resp.json().get("message", f"El backend respondió {resp.status}"))
        return resp.json()

    # --------------------------------------------------------------- internos
    def _auth(self, headers: dict) -> dict:
        return {**headers, "Authorization": "Bearer " + self.config.agent_key, "User-Agent": USER_AGENT}

    def _api(self, path: str) -> str:
        return self.config.api_url.rstrip("/") + path

    def _fetch(self, url: str, limit: int, accept: str) -> _Response:
        return _http("GET", url, self._auth({"Accept": accept, "crawler-max-price": fmt(limit)}))

    def _result(self, resp: _Response) -> Result:
        if resp.status >= 400:
            raise PeajeError(f"El sitio respondió {resp.status}")
        charged = resp.headers.get("crawler-charged")
        return Result(url=resp.url, status=resp.status, text=resp.body.decode("utf-8", "replace"),
                      content_type=resp.headers.get("content-type", ""), charged=charged or "0.00",
                      balance=resp.headers.get("x-peaje-balance", ""), paid=charged is not None)

    def _topup(self, option: dict, price: int) -> None:
        extra = option.get("extra") or {}
        site_id = str(option.get("payTo", ""))
        endpoint = str(extra.get("request_endpoint", ""))
        ours = urllib.parse.urlsplit(self.config.api_url)
        theirs = urllib.parse.urlsplit(endpoint)
        if (theirs.scheme, theirs.netloc) != (ours.scheme, ours.netloc):
            raise PeajeError(f"Este sitio cobra con otro backend ({theirs.netloc or 'desconocido'}). No pagué nada.")

        pending = self.config.pending_for(site_id)
        if pending:
            request_id = pending["request_id"]
            self.on_wait("Ya hay un push CoDi pendiente para este sitio. Apruébalo en tu app bancaria.")
        else:
            pocket = cents(self.config.pocket)
            suggested = cents(extra.get("pocket_topup") or self.config.pocket)
            amount = max(min(suggested, pocket), price)
            if amount > pocket:
                raise PriceTooHigh(f"El artículo (${fmt(price)}) no cabe en tu bolsillo por sitio (${fmt(pocket)}).")
            resp = _http("POST", self._api("/agents/request"),
                         self._auth({"Content-Type": "application/json", "Accept": "application/json"}),
                         json.dumps({"site_id": site_id, "amount": fmt(amount)}).encode())
            data = resp.json()
            if resp.status != 202:
                raise PeajeError(data.get("message") or f"No pude pedir la recarga ({resp.status})")
            request_id = data["request_id"]
            self.config.remember_pending(site_id, data)
            self.on_wait(data.get("message") or "Te mandé un push CoDi. Apruébalo en tu app bancaria.")

        deadline = time.time() + self.approval_timeout
        while time.time() < deadline:
            resp = _http("GET", self._api(f"/agents/request/{request_id}"), self._auth({"Accept": "application/json"}))
            status = resp.json().get("status")
            if status == "PAID":
                self.config.forget_pending(site_id)
                return
            if status in ("EXPIRED", "AMOUNT_MISMATCH") or resp.status == 404:
                self.config.forget_pending(site_id)
                raise PeajeError("El push CoDi no se aprobó a tiempo. No se cobró el artículo.")
            time.sleep(self.poll_every)
        raise ApprovalTimeout("Sigo esperando que apruebes el push CoDi. Vuelve a pedir el artículo cuando lo apruebes.")


def get(url: str, max_price: str | None = None, **kwargs) -> Result:
    """Atajo: lee la configuración de ~/.peaje402 y paga si hace falta."""
    return Peaje(**kwargs).get(url, max_price=max_price)


__all__ = ["Peaje", "Result", "PeajeError", "PriceTooHigh", "ApprovalTimeout", "NotConfigured", "get", "load_config", "Config"]
