from __future__ import annotations

from decimal import ROUND_CEILING, Decimal, InvalidOperation


class InvalidKobo(ValueError):
    """A money amount is not a positive integer number of kobo."""


def require_kobo(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise InvalidKobo("amount must be a positive integer number of kobo")
    return value


def percentage_fee_kobo(amount_kobo: int, basis_points: int) -> int:
    require_kobo(amount_kobo)
    if isinstance(basis_points, bool) or not isinstance(basis_points, int) or basis_points < 0:
        raise ValueError("basis_points must be a non-negative integer")
    fee = (Decimal(amount_kobo) * Decimal(basis_points) / Decimal(10_000)).quantize(Decimal("1"), rounding=ROUND_CEILING)
    return int(fee)


def parse_kobo(value) -> int:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise InvalidKobo("amount must be a valid naira value") from None
    if not amount.is_finite() or amount < 0 or amount != amount.quantize(Decimal("0.01")):
        raise InvalidKobo("amount must have at most two decimal places")
    return int(amount * 100)
