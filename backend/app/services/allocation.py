"""Deterministic largest-remainder (Hamilton) allocation of money between people.

All splits in SplitEasy are stored as positive whole cents that sum exactly to the
expense total. This module is the single source of truth for computing those shares
for manual equal, percentage and shares splits, and for receipt line-item equal
assignments.

The allocator is pure: same inputs always give the same output regardless of the
order in which participants are supplied.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from decimal import Decimal
from fractions import Fraction

CENT = Decimal("0.01")
#: Maximum magnitude storable in Numeric(10, 2) columns.
MAX_MONEY = Decimal("99999999.99")


class AllocationError(ValueError):
    """Raised when a total cannot be allocated into the requested shares."""


def total_cents(value: Decimal) -> int:
    """Return the exact integer-cents representation of ``value``.

    Rejects non-finite values and values with more than two decimal places, even
    if an internal caller bypassed schema validation.
    """
    if not value.is_finite():
        raise AllocationError("Amount must be a finite number")
    scaled = value * 100
    integral = scaled.to_integral_value()
    if integral != scaled:
        raise AllocationError("Amount must have at most 2 decimal places")
    return int(integral)


def format_rand(value: Decimal) -> str:
    """Format a decimal amount with a leading R, e.g. R12.30."""
    return f"R{value.quantize(CENT):.2f}"


def _ordered_indexes(user_ids: Sequence[uuid.UUID]) -> list[int]:
    """Participant order used for tie-breaking: ascending string form of user id."""
    return sorted(range(len(user_ids)), key=lambda index: str(user_ids[index]))


def allocate_equal(
    total: Decimal, user_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, Decimal]:
    """Split ``total`` equally among ``user_ids`` using largest-remainder rounding.

    Every share is a positive whole cent and the shares sum exactly to ``total``.
    Raises :class:`AllocationError` when there are fewer cents than participants
    (or the total is invalid), so callers can reject before writing anything.
    """
    if not user_ids:
        raise AllocationError("At least one participant is required")
    cents = total_cents(total)
    if cents <= 0:
        raise AllocationError("Amount must be positive")
    if cents < len(user_ids):
        raise AllocationError(
            f"{format_rand(total)} is too small to split equally between "
            f"{len(user_ids)} people. Each person must get at least R0.01."
        )
    base, remainder = divmod(cents, len(user_ids))
    order = _ordered_indexes(user_ids)
    shares: dict[uuid.UUID, Decimal] = {}
    for position, index in enumerate(order):
        extra = 1 if position < remainder else 0
        shares[user_ids[index]] = Decimal(base + extra) / 100
    return shares


def allocate_weights(
    total: Decimal, user_ids: Sequence[uuid.UUID], weights: Sequence[Decimal]
) -> dict[uuid.UUID, Decimal]:
    """Allocate ``total`` proportionally to ``weights`` with largest-remainder rounding.

    Weights must be positive rationals (Decimal is converted exactly). Shares sum
    exactly to ``total`` but individual shares may floor to R0.00 when a weight is
    negligible; callers decide whether that is acceptable.
    """
    if not user_ids or len(user_ids) != len(weights):
        raise AllocationError("Weights must be provided for every participant")
    if any(not weight.is_finite() or weight <= 0 for weight in weights):
        raise AllocationError("Weights must be positive numbers")
    cents = total_cents(total)
    if cents <= 0:
        raise AllocationError("Amount must be positive")

    weight_fractions = [Fraction(weight) for weight in weights]
    weight_sum = sum(weight_fractions, Fraction(0))
    ideals = [Fraction(cents) * weight / weight_sum for weight in weight_fractions]

    floors = [int(ideal) for ideal in ideals]
    remainders = [ideal - floor for ideal, floor in zip(ideals, floors, strict=True)]
    leftover = cents - sum(floors)
    # Leftover is always < number of participants: hand one cent to the largest
    # fractional remainders, ties broken by ascending user id string.
    order = sorted(range(len(user_ids)), key=lambda index: (-remainders[index], str(user_ids[index])))
    for position in range(leftover):
        floors[order[position]] += 1

    return {user_ids[i]: Decimal(floors[i]) / 100 for i in range(len(user_ids))}
