"""Helpers for handling monetary values.

Money is never represented as a float: binary floating point cannot represent
most decimal fractions exactly, so accumulating float amounts silently drifts by
fractions of a cent. Amounts stay in `Decimal` end to end and are only rounded
once, at the API boundary, via `quantize_money`.
"""

from decimal import Decimal, ROUND_HALF_UP

CENTS = Decimal("0.01")


def quantize_money(amount: Decimal) -> Decimal:
    """Round an amount to 2 decimal places using banker-safe half-up rounding.

    `total_amount` is stored as NUMERIC(10, 3), so sums can carry sub-cent
    precision (e.g. 333.333). Rounding the total once - rather than each
    reservation - keeps the reported figure within half a cent of the true sum.
    """
    return amount.quantize(CENTS, rounding=ROUND_HALF_UP)


def format_money(amount: Decimal) -> str:
    """Serialize an amount for JSON as an exact decimal string."""
    return str(quantize_money(amount))
