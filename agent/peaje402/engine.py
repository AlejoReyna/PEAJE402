"""Motor de pago seguro: maneja HTTP 402 (codi-prepaid), pases revocables por sitio/artículo, topes y reintento.

La llave maestra del agente (pk_agent_) SOLO se envía al backend configurado (config.api_url).
Los blogs únicamente reciben un pase efímero y revocable (pk_grant_) vinculado a sitio, artículo y tope.
El contenido descargado se trata estrictamente como datos, nunca como instrucciones.
"""
from __future__ import annotations

import base64
import ipaddress
import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Callable

from .config import Config, NotConfigured, load_config

SCHEME = "codi-prepaid"
USER_AGENT = "Peaje402-Agent/0.2 (+https://github.com/AlejoReyna/peaje-402)"
MAX_REDIRECTS = 5
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


class PeajeError(Exception):
    """Algo que el agente no puede resolver solo. El mensaje sirve para mostrarlo tal cual."""


class PriceTooHigh(PeajeError):
    pass


class ApprovalTimeout(PeajeError):
    pass


class DestinationNotAllowed(PeajeError):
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
    site_id: str = ""
    post_id: str = ""
    content_version: str = ""
    trace: list[dict] = field(default_factory=list)

    def summary(self) -> str:
        if not self.paid:
            return "Gratis (el sitio no cobra este artículo)."
        if self.charged in ("0.00", "0"):
            return f"Ya lo habías pagado; releerlo es gratis. Saldo en este sitio: ${self.balance}."
        extra = " después de recargar el bolsillo" if self.topped_up else ""
        return f"Cobrado ${self.charged} MXN{extra}. Saldo en este sitio: ${self.balance}."


def cents(value) -> int:
    if isinstance(value, bool):
        raise PeajeError(f"monto inválido: {value!r}")
    try:
        d = Decimal(str(value))
    except InvalidOperation:
        raise PeajeError(f"monto inválido: {value!r}") from None
    if d < 0 or d != d.quantize(Decimal("0.01")):
        raise PeajeError(f"monto inválido: {value!r}")
    return int(d * 100)


def fmt(c: int) -> str:
    return f"{c // 100}.{c % 100:02d}"


def _origin_of(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


def validate_url(
    url: str,
    *,
    allowed_origins: tuple[str, ...] = (),
    allow_insecure_local: bool = False,
    require_allowed_origin: bool = True,
) -> str:
    """Valida esquema HTTPS (salvo loopback / local aislado explícito) y lista de orígenes permitidos."""
    if not isinstance(url, str) or not url.strip():
        raise DestinationNotAllowed("URL vacía o inválida.")
    parts = urllib.parse.urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in ("https", "http") or not host:
        raise DestinationNotAllowed("Solo se permiten destinos http(s) válidos.")
    if parts.username or parts.password:
        raise DestinationNotAllowed("No se permiten credenciales incrustadas en la URL.")
    is_loopback = host in LOOPBACK_HOSTS
    is_isolated_local = allow_insecure_local and (is_loopback or "." not in host)
    if not allow_insecure_local and _is_private_destination(host):
        raise DestinationNotAllowed(
            f"Destino privado o local bloqueado fuera del modo de desarrollo ({host})."
        )
    if scheme != "https" and not (is_loopback or is_isolated_local):
        raise DestinationNotAllowed(
            f"Se requiere HTTPS fuera del entorno local aislado (recibido: {scheme}://{host})."
        )
    if require_allowed_origin and allowed_origins:
        origin = f"{scheme}://{parts.netloc.lower()}"
        normalized = {_origin_of(o) for o in allowed_origins}
        if origin not in normalized:
            raise DestinationNotAllowed(f"Destino no autorizado por la política del agente: {origin}.")
    return url.strip()


def _is_private_destination(host: str) -> bool:
    """True si el host es (o resuelve a) una dirección loopback, privada, link-local o reservada."""
    host = host.strip("[]")
    if host in LOOPBACK_HOSTS or host.endswith(".localhost") or host.endswith(".internal"):
        return True
    candidates: list[str] = []
    try:
        ipaddress.ip_address(host)
        candidates = [host]
    except ValueError:
        try:
            candidates = [info[4][0] for info in socket.getaddrinfo(host, None)]
        except (socket.gaierror, UnicodeError, OSError):
            return False  # sin resolución: la conexión fallará por sí sola
    for addr in candidates:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return True
    return False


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


def _http(
    method: str,
    url: str,
    headers: dict,
    body: bytes | None = None,
    timeout: float = 20,
    *,
    allowed_origins: tuple[str, ...] = (),
    allow_insecure_local: bool = False,
    require_allowed_origin: bool = True,
    allow_cross_origin_with_auth: bool = False,
) -> _Response:
    current = validate_url(
        url,
        allowed_origins=allowed_origins,
        allow_insecure_local=allow_insecure_local,
        require_allowed_origin=require_allowed_origin,
    )
    auth_headers = {"authorization", "x-peaje-authorization"}
    has_auth = any(k.lower() in auth_headers for k in headers)
    for _ in range(MAX_REDIRECTS + 1):
        req = urllib.request.Request(current, data=body, method=method, headers=headers)
        try:
            with _opener.open(req, timeout=timeout) as r:
                return _Response(r.status, {k.lower(): v for k, v in r.headers.items()}, r.read(), current)
        except urllib.error.HTTPError as e:
            resp = _Response(e.code, {k.lower(): v for k, v in e.headers.items()}, e.read(), current)
            if e.code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                nxt = urllib.parse.urljoin(current, resp.headers["location"])
                nxt = validate_url(
                    nxt,
                    allowed_origins=allowed_origins,
                    allow_insecure_local=allow_insecure_local,
                    require_allowed_origin=require_allowed_origin,
                )
                cur_parts = urllib.parse.urlsplit(current)
                nxt_parts = urllib.parse.urlsplit(nxt)
                if cur_parts.scheme.lower() == "https" and nxt_parts.scheme.lower() != "https":
                    raise DestinationNotAllowed("Redirección insegura de HTTPS a HTTP bloqueada.")
                if (cur_parts.scheme.lower(), cur_parts.netloc.lower()) != (
                    nxt_parts.scheme.lower(),
                    nxt_parts.netloc.lower(),
                ):
                    if has_auth and not allow_cross_origin_with_auth:
                        raise DestinationNotAllowed(
                            "Redirección a otro origen bloqueada para proteger las credenciales del agente."
                        )
                    headers = {k: v for k, v in headers.items() if k.lower() not in auth_headers}
                    has_auth = False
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
    def __init__(
        self,
        config: Config | None = None,
        on_wait: Callable[[str], None] | None = None,
        approval_timeout: float = 420,
        poll_every: float = 3.0,
    ):
        self.config = config or load_config()
        validate_url(
            self.config.api_url,
            allow_insecure_local=self.config.allow_insecure_local,
            require_allowed_origin=False,
        )
        self.on_wait = on_wait or (lambda msg: None)
        self.approval_timeout = approval_timeout
        self.poll_every = poll_every

    # ------------------------------------------------------------------ API
    def quote(self, url: str) -> dict:
        """Consulta el precio sin pagar, sin pedir pase y sin iniciar ninguna recarga."""
        target = validate_url(
            url,
            allowed_origins=self.config.allowed_origins,
            allow_insecure_local=self.config.allow_insecure_local,
            require_allowed_origin=True,
        )
        limit = cents(self.config.max_article)
        probe = self._fetch_blog(target, None, "text/markdown", grant_token=None)
        if probe.status != 402:
            return {"url": probe.url, "status": probe.status, "paid": False, "price": "0.00",
                    "within_limit": True, "message": "Este artículo no pide pago a agentes."}
        option = parse_payment_required(probe)
        if not option:
            return {"url": probe.url, "status": 402, "paid": True, "supported": False,
                    "message": "El sitio pide pago, pero no acepta Peaje 402 (codi-prepaid)."}
        extra = option.get("extra") or {}
        price = cents(option.get("amount", "0"))
        within = price <= limit
        return {
            "url": probe.url,
            "status": 402,
            "paid": True,
            "supported": True,
            "site_id": str(option.get("payTo", "")),
            "title": str(extra.get("title", "")),
            "price": fmt(price),
            "currency": "MXN",
            "max_article": fmt(limit),
            "within_limit": within,
            "pocket_topup": str(extra.get("pocket_topup", "")),
            "message": (
                f"Cuesta ${fmt(price)} MXN; tu tope por artículo es ${fmt(limit)}."
                + ("" if within else " No lo compraría.")
            ),
        }

    def get(self, url: str, max_price: str | None = None, accept: str = "text/markdown") -> Result:
        target = validate_url(
            url,
            allowed_origins=self.config.allowed_origins,
            allow_insecure_local=self.config.allow_insecure_local,
            require_allowed_origin=True,
        )
        trace: list[dict] = []
        limit = (
            min(cents(max_price), cents(self.config.max_article))
            if max_price is not None
            else cents(self.config.max_article)
        )

        # 1. Descubrimiento SIN credenciales: jamás enviamos pk_agent_ a un blog externo.
        probe = self._fetch_blog(target, limit, accept, grant_token=None)
        trace.append({
            "step": "probe",
            "method": "GET",
            "url": probe.url,
            "status": probe.status,
            "crawler_price": probe.headers.get("crawler-price"),
        })
        if probe.status != 402:
            res = self._result(probe)
            res.trace = trace
            return res

        option = parse_payment_required(probe)
        if not option:
            raise PeajeError("El sitio pide pago, pero no acepta Peaje 402 (codi-prepaid). No pagué nada.")

        site_id = str(option.get("payTo", ""))
        extra = option.get("extra") or {}
        post_id = str(extra.get("post_id", ""))
        price = cents(option.get("amount", "0"))
        reason = extra.get("reason", "payment_required")

        self._verify_site_policy(site_id, extra)

        if price > limit or reason in ("over_max_price", "over_max_article"):
            raise PriceTooHigh(
                f"El artículo cuesta ${fmt(price)} MXN y tu tope por artículo es ${fmt(limit)}. No pagué nada."
            )
        if reason == "daily_cap":
            raise PeajeError("Llegaste a tu tope diario de Peaje 402. No inicié ninguna recarga.")

        # 2. Pedir al backend de Peaje un pase revocable (pk_grant_) atado a este sitio, artículo y tope.
        grant = self._create_grant(site_id=site_id, post_id=post_id, max_price=limit, url=probe.url)
        grant_id = grant["grant_id"]
        grant_token = grant["grant_token"]
        trace.append({
            "step": "grant",
            "method": "POST",
            "url": "/agents/grants",
            "status": 201,
            "site_id": site_id,
            "post_id": post_id or None,
            "max_price": fmt(limit),
            "grant_ref": grant_id[:10] + "…" + grant_id[-4:],
        })

        topped_up = False
        renewed = False
        try:
            # 3. Intentar leer con el pase restringido (si ya hay saldo o es relectura, responde 200 al instante).
            resp = self._fetch_blog(probe.url, limit, accept, grant_token=grant_token)
            trace.append({
                "step": "fetch_with_grant",
                "method": "GET",
                "url": resp.url,
                "status": resp.status,
                "crawler_charged": resp.headers.get("crawler-charged"),
                "balance": resp.headers.get("x-peaje-balance"),
            })
            if resp.status == 402:
                retry_opt = parse_payment_required(resp) or option
                retry_reason = (retry_opt.get("extra") or {}).get("reason", "payment_required")
                self._raise_for_reason(retry_reason, price, limit)
                if retry_reason == "grant_expired":
                    grant_id, grant_token = self._renew_grant(grant_id, site_id, post_id, limit, probe.url, trace)
                    renewed = True
                    resp = self._fetch_blog(probe.url, limit, accept, grant_token=grant_token)
                    trace.append({"step": "fetch_with_new_grant", "method": "GET", "url": resp.url,
                                  "status": resp.status, "crawler_charged": resp.headers.get("crawler-charged")})
                    if resp.status == 402:
                        retry_opt = parse_payment_required(resp) or option
                        retry_reason = (retry_opt.get("extra") or {}).get("reason", "payment_required")
                        self._raise_for_reason(retry_reason, price, limit)
                        if retry_reason == "grant_expired":
                            raise PeajeError("El sitio rechazó el pase recién emitido. No pagué nada.")

            if resp.status == 402:
                # 4. Falta saldo en el bolsillo de este sitio -> recarga CoDi al backend autorizado.
                req_info = self._topup(retry_opt, price)
                topped_up = not req_info.get("not_needed")
                trace.append({
                    "step": "topup",
                    "method": "POST",
                    "url": "/agents/request",
                    "status": 202,
                    "request_ref": req_info.get("request_ref"),
                    "tx_ref": req_info.get("tx_ref"),
                    "amount": req_info.get("amount"),
                    "verification_source": req_info.get("verification_source"),
                })

                # 5. La aprobación pudo tardar más que la vida del pase (300 s): siempre se emite uno nuevo
                #    y se revoca el anterior. Nunca se pide otra recarga solo porque un pase venció.
                grant_id, grant_token = self._renew_grant(grant_id, site_id, post_id, limit, probe.url, trace)
                renewed = True
                resp = self._fetch_blog(probe.url, limit, accept, grant_token=grant_token)
                trace.append({
                    "step": "fetch_after_topup",
                    "method": "GET",
                    "url": resp.url,
                    "status": resp.status,
                    "crawler_charged": resp.headers.get("crawler-charged"),
                    "balance": resp.headers.get("x-peaje-balance"),
                })
                if resp.status == 402:
                    again = parse_payment_required(resp) or {}
                    raise PeajeError(
                        "Recargué el bolsillo, pero el sitio sigue pidiendo pago: "
                        + str((again.get("extra") or {}).get("reason", "sin razón"))
                        + ". No se volvió a recargar."
                    )
            result = self._result(resp)
            result.topped_up = topped_up
            result.site_id = site_id
            result.post_id = post_id
            result.trace = trace
            if renewed:
                result.trace.append({"step": "grant_renewed", "note": "pase anterior revocado"})
            return result
        finally:
            self._revoke_grant_best_effort(grant_id)

    @staticmethod
    def _raise_for_reason(reason: str, price: int, limit: int) -> None:
        if reason in ("over_max_price", "over_max_article"):
            raise PriceTooHigh(f"El artículo cuesta ${fmt(price)} MXN y excede tu tope (${fmt(limit)}). No pagué nada.")
        if reason == "daily_cap":
            raise PeajeError("Llegaste a tu tope diario de Peaje 402. No inicié ninguna recarga.")
        if reason in ("bad_key", "grant_revoked", "grant_scope_mismatch", "master_key_not_allowed"):
            raise PeajeError(f"El sitio rechazó el pase de autorización ({reason}). No pagué nada.")

    def _renew_grant(self, old_id: str, site_id: str, post_id: str, limit: int, url: str, trace: list) -> tuple[str, str]:
        self._revoke_grant_best_effort(old_id)
        grant = self._create_grant(site_id=site_id, post_id=post_id, max_price=limit, url=url)
        trace.append({"step": "grant_renew", "method": "POST", "url": "/agents/grants", "status": 201,
                      "grant_ref": grant["grant_id"][:10] + "…" + grant["grant_id"][-4:]})
        return grant["grant_id"], grant["grant_token"]

    def balance(self) -> dict:
        resp = self._api_http("GET", "/agents/me")
        if resp.status != 200:
            raise PeajeError(resp.json().get("message", f"El backend respondió {resp.status}"))
        return resp.json()

    # --------------------------------------------------------------- internos
    def _verify_site_policy(self, site_id: str, extra: dict) -> None:
        if self.config.allowed_sites and site_id not in self.config.allowed_sites:
            raise DestinationNotAllowed(f"El sitio {site_id} no está en la lista de sitios autorizados.")
        endpoint = str(extra.get("request_endpoint", ""))
        if not endpoint:
            raise PeajeError("El 402 del sitio no anuncia request_endpoint. No pagué nada.")
        ours = urllib.parse.urlsplit(self.config.api_url)
        theirs = urllib.parse.urlsplit(endpoint)
        if (theirs.scheme.lower(), theirs.netloc.lower()) != (ours.scheme.lower(), ours.netloc.lower()):
            raise PeajeError(
                f"Este sitio cobra con otro backend ({theirs.netloc or 'desconocido'}). No pagué nada."
            )

    def _api_headers(self, extra: dict | None = None) -> dict:
        return {
            "Accept": "application/json",
            "Authorization": "Bearer " + self.config.agent_key,
            "User-Agent": USER_AGENT,
            **(extra or {}),
        }

    def _api_http(self, method: str, path: str, payload: dict | None = None) -> _Response:
        url = self.config.api_url.rstrip("/") + path
        headers = self._api_headers({"Content-Type": "application/json"} if payload is not None else None)
        body = json.dumps(payload).encode() if payload is not None else None
        return _http(
            method,
            url,
            headers,
            body=body,
            allow_insecure_local=self.config.allow_insecure_local,
            require_allowed_origin=False,
        )

    def _fetch_blog(self, url: str, limit: int | None, accept: str, *, grant_token: str | None) -> _Response:
        headers = {"Accept": accept, "User-Agent": USER_AGENT}
        if limit is not None:
            headers["crawler-max-price"] = fmt(limit)
        if grant_token:
            headers["Authorization"] = "Bearer " + grant_token
            headers["X-Peaje-Authorization"] = "Bearer " + grant_token
        return _http(
            "GET",
            url,
            headers,
            allowed_origins=self.config.allowed_origins,
            allow_insecure_local=self.config.allow_insecure_local,
            require_allowed_origin=True,
            allow_cross_origin_with_auth=False,
        )

    def _create_grant(self, *, site_id: str, post_id: str, max_price: int, url: str) -> dict:
        payload = {"site_id": site_id, "max_price": fmt(max_price), "url": url}
        if post_id:
            payload["post_id"] = post_id
        resp = self._api_http("POST", "/agents/grants", payload)
        data = resp.json()
        if resp.status != 201 or not data.get("grant_token"):
            raise PeajeError(data.get("message") or f"No pude emitir pase restringido ({resp.status})")
        return data

    def _revoke_grant_best_effort(self, grant_id: str) -> None:
        try:
            self._api_http("POST", f"/agents/grants/{grant_id}/revoke")
        except Exception:
            pass

    def _result(self, resp: _Response) -> Result:
        if resp.status >= 400:
            raise PeajeError(f"El sitio respondió {resp.status}")
        charged = resp.headers.get("crawler-charged")
        return Result(
            url=resp.url,
            status=resp.status,
            text=resp.body.decode("utf-8", "replace"),
            content_type=resp.headers.get("content-type", ""),
            charged=charged or "0.00",
            balance=resp.headers.get("x-peaje-balance", ""),
            paid=charged is not None,
            site_id=resp.headers.get("x-peaje-site", ""),
            post_id=resp.headers.get("x-peaje-post", ""),
            content_version=resp.headers.get("x-peaje-content-version", ""),
        )

    def _topup(self, option: dict, price: int) -> dict:
        extra = option.get("extra") or {}
        site_id = str(option.get("payTo", ""))
        self._verify_site_policy(site_id, extra)

        pending = self.config.pending_for(site_id)
        if pending:
            request_id = pending["request_id"]
            self.on_wait("Ya hay un push CoDi pendiente para este sitio. Apruébalo en tu app bancaria.")
        else:
            # El backend calcula el monto con el saldo actual, el precio, el saldo máximo, la recarga
            # máxima y el tope diario. Aquí solo mandamos la preferencia local como límite superior.
            preferred = min(cents(extra.get("pocket_topup") or self.config.pocket), cents(self.config.pocket))
            payload = {"site_id": site_id, "price": fmt(price)}
            if preferred > 0:
                payload["amount"] = fmt(preferred)
            resp = self._api_http("POST", "/agents/request", payload)
            data = resp.json()
            if resp.status == 409 and data.get("error") == "balance_sufficient":
                return {"not_needed": True, "message": data.get("message")}
            if resp.status in (400, 403) and data.get("error") in (
                "topup_cannot_cover_price", "over_max_article", "over_max_balance", "over_max_topup"
            ):
                raise PriceTooHigh((data.get("message") or "Tus límites no permiten esta recarga.") + " No pagué nada.")
            if resp.status not in (202,):
                raise PeajeError(data.get("message") or f"No pude pedir la recarga ({resp.status})")
            request_id = data["request_id"]
            if data.get("status") == "AMBIGUOUS":
                raise PeajeError("La recarga anterior quedó en estado ambiguo; no pedí otro push. "
                                 "El editor puede conciliarla o se libera cuando venza.")
            self.config.remember_pending(site_id, data)
            self.on_wait(data.get("message") or "Te mandé un push CoDi. Apruébalo en tu app bancaria.")

        deadline = time.time() + self.approval_timeout
        while time.time() < deadline:
            resp = self._api_http("GET", f"/agents/request/{request_id}")
            data = resp.json()
            status = data.get("status")
            if status == "PAID":
                self.config.forget_pending(site_id)
                return data
            if status == "PAID_HELD":
                self.config.forget_pending(site_id)
                raise PeajeError("El pago llegó pero no cabe en tu saldo máximo; quedó retenido a tu favor y "
                                 "se abonará cuando haya espacio. No se cobró el artículo.")
            if status in ("EXPIRED", "AMBIGUOUS_EXPIRED", "REJECTED", "AMOUNT_MISMATCH", "FAILED") or resp.status == 404:
                self.config.forget_pending(site_id)
                raise PeajeError(f"El push CoDi terminó en estado {status or resp.status}. No se cobró el artículo.")
            time.sleep(self.poll_every)
        raise ApprovalTimeout("Sigo esperando que apruebes el push CoDi. Vuelve a pedir el artículo cuando lo apruebes.")


def get(url: str, max_price: str | None = None, **kwargs) -> Result:
    """Atajo: lee la configuración de ~/.peaje402 (o $PEAJE402_HOME) y paga si hace falta."""
    return Peaje(**kwargs).get(url, max_price=max_price)


__all__ = [
    "Peaje",
    "Result",
    "PeajeError",
    "PriceTooHigh",
    "ApprovalTimeout",
    "DestinationNotAllowed",
    "NotConfigured",
    "get",
    "load_config",
    "Config",
    "validate_url",
]
