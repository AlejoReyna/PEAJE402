"""Extracción determinista y reproducible de datos desde el Markdown recibido por el cliente de Peaje 402.

No utiliza llaves externas ni modelos de IA de pago: analiza estrictamente el texto real
que el plugin de WordPress devolvió tras el cobro verificado y construye la comparación.
Si cambia un precio, horario o sede en WordPress, el resultado cambia automáticamente.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_FIELD_PATTERNS = {
    "event": re.compile(r"\*\*Evento:\*\*\s*(.+)", re.IGNORECASE),
    "start_time": re.compile(r"\*\*Horario de inicio:\*\*\s*(.+)", re.IGNORECASE),
    "ticket_price": re.compile(r"\*\*Costo del boleto:\*\*\s*(.+)", re.IGNORECASE),
    "venue": re.compile(r"\*\*Sede:\*\*\s*(.+)", re.IGNORECASE),
    "includes": re.compile(r"\*\*Incluye:\*\*\s*(.+)", re.IGNORECASE),
}

_TIME_RE = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_PESOS_RE = re.compile(r"\$\s*(\d+(?:,\d{3})*(?:\.\d{1,2})?)")


@dataclass
class ExtractedPlan:
    key: str
    title: str
    url: str
    peaje_cost: str
    event: str
    start_time: str
    start_minutes: int | None
    ticket_price: str
    ticket_mxn: float | None
    venue: str
    includes: str

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "title": self.title,
            "url": self.url,
            "peaje_cost": self.peaje_cost,
            "event": self.event,
            "start_time": self.start_time,
            "ticket_price": self.ticket_price,
            "venue": self.venue,
            "includes": self.includes,
        }


def _clean_md(text: str) -> str:
    return re.sub(r"[*_`]+", "", text).strip()


def _parse_minutes(text: str) -> int | None:
    m = _TIME_RE.search(text or "")
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return hh * 60 + mm
    return None


def _parse_mxn(text: str) -> float | None:
    m = _PESOS_RE.search(text or "")
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def extract_plan(key: str, url: str, markdown: str, peaje_cost: str) -> ExtractedPlan:
    """Extrae título, evento, horario, costo del boleto, sede e incluidos directamente del Markdown."""
    lines = [line.strip() for line in (markdown or "").splitlines() if line.strip()]
    title = ""
    for line in lines:
        if line.startswith("# "):
            title = _clean_md(line[2:])
            break
    fields: dict[str, str] = {}
    for name, pattern in _FIELD_PATTERNS.items():
        m = pattern.search(markdown or "")
        fields[name] = _clean_md(m.group(1)) if m else "Dato no encontrado en el artículo"

    return ExtractedPlan(
        key=key,
        title=title or f"Artículo {key}",
        url=url,
        peaje_cost=peaje_cost,
        event=fields["event"],
        start_time=fields["start_time"],
        start_minutes=_parse_minutes(fields["start_time"]),
        ticket_price=fields["ticket_price"],
        ticket_mxn=_parse_mxn(fields["ticket_price"]),
        venue=fields["venue"],
        includes=fields["includes"],
    )


def build_comparison(
    plans: list[ExtractedPlan],
    *,
    skipped: list[dict],
    balance: str,
    total_spent: str,
    reread_info: dict | None = None,
) -> dict:
    """Genera una comparación determinista a partir de los planes realmente comprados."""
    if not plans:
        return {
            "mode": "deterministic_extractor",
            "mode_label": "Cliente determinista sin llaves externas · extracción reproducible desde Markdown",
            "complete": False,
            "headline": "Aún no se ha comprado ninguna fuente editorial.",
            "summary": "Aprueba la recarga CoDi simulada para que el agente pueda consultar las fuentes autorizadas dentro de su presupuesto.",
            "earlier_plan": None,
            "cheaper_ticket_plan": None,
            "plans": [],
            "skipped": skipped,
            "missing_explanation": "No se descargó ninguna fuente todavía.",
            "total_spent": total_spent,
            "balance": balance,
            "reread": reread_info,
        }

    if len(plans) == 1:
        only = plans[0]
        skipped_reasons = "; ".join(
            f"{s['title']} (${s['price']} MXN: {s['reason']})" for s in skipped
        )
        missing_msg = (
            f"Con este presupuesto solo pude comprar 1 fuente ({only.event}). "
            f"Quedó pendiente consultar un segundo plan de fin de semana para comparar horarios y precios; "
            f"no inventé datos ni inicié una segunda recarga CoDi."
        )
        if skipped_reasons:
            missing_msg += f" Fuentes omitidas: {skipped_reasons}."
        return {
            "mode": "deterministic_extractor",
            "mode_label": "Cliente determinista sin llaves externas · extracción reproducible desde Markdown",
            "complete": False,
            "headline": f"Solo alcanzó para 1 fuente: {only.event}",
            "summary": (
                f"{only.event} cuesta {only.ticket_price}, inicia a las {only.start_time} "
                f"en {only.venue}. {missing_msg}"
            ),
            "earlier_plan": None,
            "cheaper_ticket_plan": None,
            "plans": [only.to_dict()],
            "skipped": skipped,
            "missing_explanation": missing_msg,
            "total_spent": total_spent,
            "balance": balance,
            "reread": reread_info,
        }

    with_time = [p for p in plans if p.start_minutes is not None]
    earlier = min(with_time, key=lambda p: p.start_minutes) if with_time else None

    with_price = [p for p in plans if p.ticket_mxn is not None]
    cheaper = min(with_price, key=lambda p: p.ticket_mxn) if with_price else None

    parts = []
    for p in plans:
        parts.append(f"{p.event} cuesta {p.ticket_price} e inicia a las {p.start_time} ({p.venue}).")
    if earlier:
        others = [p for p in plans if p.key != earlier.key]
        other_times = ", ".join(f"{o.event} ({o.start_time})" for o in others)
        parts.append(f"Empieza antes: {earlier.event} ({earlier.start_time}) frente a {other_times}.")
    if cheaper and len(with_price) >= 2:
        parts.append(f"Boleto más accesible: {cheaper.event} ({cheaper.ticket_price}).")
    if skipped:
        omitted = ", ".join(f"{s['title']} (${s['price']} MXN — {s['reason']})" for s in skipped)
        parts.append(f"Omitido por presupuesto/tope: {omitted}.")

    return {
        "mode": "deterministic_extractor",
        "mode_label": "Cliente determinista sin llaves externas · extracción reproducible desde Markdown",
        "complete": True,
        "headline": (
            f"Empieza antes: {earlier.event} ({earlier.start_time})"
            if earlier
            else f"Comparación de {len(plans)} planes en Monterrey"
        ),
        "summary": " ".join(parts),
        "earlier_plan": earlier.to_dict() if earlier else None,
        "cheaper_ticket_plan": cheaper.to_dict() if cheaper else None,
        "plans": [p.to_dict() for p in plans],
        "skipped": skipped,
        "missing_explanation": None,
        "total_spent": total_spent,
        "balance": balance,
        "reread": reread_info,
    }
