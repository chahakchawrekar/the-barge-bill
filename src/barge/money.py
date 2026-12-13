"""Exact USD arithmetic. Keep sub-cent intermediate values until the rule says to round."""
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


def rounded(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError("Expected a finite Decimal")
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def to_cents(value: Decimal) -> int:
    return int(rounded(value) * 100)
