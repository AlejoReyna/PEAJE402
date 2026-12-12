"""Dinero en centavos enteros. Nunca usamos float para saldos."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

_AMOUNT = re.compile(r"^\d{1,7}(\.\d{1,2})?$")
MAX_CENTS = 1_000_000 * 100  # tope de pey para un push


class MoneyError(ValueError):
    pass


def to_cents(value: object) -> int:
    """Convierte "5", "5.5", "5.00", 5 o 5.5 a centavos. Rechaza negativos y más de 2 decimales."""
    if isinstance(value, bool):
        raise MoneyError("monto inválido")
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, float):
        text = format(Decimal(str(value)).normalize(), "f")
    elif isinstance(value, str):
        text = value.strip()
    else:
        raise MoneyError("monto inválido")
    if not _AMOUNT.match(text):
        raise MoneyError("monto inválido")
    try:
        cents = int((Decimal(text) * 100).to_integral_exact())
    except InvalidOperation as exc:  # pragma: no cover - el regex ya filtra
        raise MoneyError("monto inválido") from exc
    if cents > MAX_CENTS:
        raise MoneyError("monto demasiado grande")
    return cents


def fmt(cents: int) -> str:
    """500 -> "5.00"."""
    sign = "-" if cents < 0 else ""
    cents = abs(int(cents))
    return f"{sign}{cents // 100}.{cents % 100:02d}"


def to_pey_amount(cents: int) -> float:
    """pey recibe el monto como número JSON con hasta 2 decimales."""
    return float(Decimal(cents) / 100)
