"""Validated money and percentage types for user-supplied API input."""

from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, Field

from app.services.allocation import AllocationError, MAX_MONEY, total_cents


def validate_money(value: Decimal) -> Decimal:
    """Accept only finite decimal amounts that are an exact number of cents.

    ``"10.500"`` is accepted (it equals R10.50), ``"10.005"`` and ``NaN``/``Infinity``
    are rejected. Values beyond the Numeric(10, 2) maximum are rejected so the
    database never silently rounds a user-supplied amount.
    """
    if not value.is_finite():
        raise ValueError("Amount must be a finite number")
    try:
        total_cents(value)
    except AllocationError as exc:
        raise ValueError(str(exc)) from exc
    if abs(value) > MAX_MONEY:
        raise ValueError("Amount must be at most 99999999.99")
    return value


#: Any user-supplied monetary amount: exact cents, finite, within Numeric(10, 2).
Money = Annotated[Decimal, AfterValidator(validate_money)]

#: Percentages: 0-100 with at most two decimals (stored as Numeric(5, 2)).
Percent = Annotated[Decimal, Field(max_digits=5, decimal_places=2, ge=0, le=100)]

#: Split weights: positive, at most two decimals, bounded to a sane maximum.
Weight = Annotated[Decimal, Field(max_digits=7, decimal_places=2, gt=0, le=1000)]
