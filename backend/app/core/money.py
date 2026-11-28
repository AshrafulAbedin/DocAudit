"""Decimal → text, exactly, the same way everywhere (API, issues, audit trail, CSV)."""

from decimal import Decimal


def plain_number(value: Decimal) -> str:
    """No exponent, no padding zeros: 10.0000 → "10", 0.001250 → "0.00125"."""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in {"", "-0"} else text


def money_text(value: Decimal) -> str:
    """At least two decimals, never rounded: 1150.0000 → "1150.00", 0.0012 → "0.0012"."""
    text = plain_number(value)
    whole, _, cents = text.partition(".")
    return f"{whole}.{cents.ljust(2, '0')}"
