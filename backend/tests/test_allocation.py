"""Unit tests for the largest-remainder allocation helper."""

import random
import uuid
from decimal import Decimal

import pytest

from app.services.allocation import (
    AllocationError,
    allocate_equal,
    allocate_weights,
    total_cents,
)


def ids(count: int) -> list[uuid.UUID]:
    return [uuid.uuid5(uuid.NAMESPACE_DNS, f"user-{i}") for i in range(count)]


def test_total_cents_exact_and_rejected() -> None:
    assert total_cents(Decimal("10")) == 1000
    assert total_cents(Decimal("10.5")) == 1050
    assert total_cents(Decimal("10.500")) == 1050
    with pytest.raises(AllocationError):
        total_cents(Decimal("10.005"))
    with pytest.raises(AllocationError):
        total_cents(Decimal("NaN"))


def test_hundred_among_seven() -> None:
    users = ids(7)
    shares = allocate_equal(Decimal("100.00"), users)
    values = list(shares.values())
    assert sorted(values) == [Decimal("14.28")] * 3 + [Decimal("14.29")] * 4
    assert sum(values) == Decimal("100.00")
    assert max(values) - min(values) == Decimal("0.01")


def test_ten_among_three() -> None:
    users = ids(3)
    shares = allocate_equal(Decimal("10.00"), users)
    assert sorted(shares.values()) == [Decimal("3.33"), Decimal("3.33"), Decimal("3.34")]


def test_three_cents_among_two() -> None:
    users = ids(2)
    shares = allocate_equal(Decimal("0.03"), users)
    assert sorted(shares.values()) == [Decimal("0.01"), Decimal("0.02")]


def test_exact_division_unchanged() -> None:
    users = ids(4)
    shares = allocate_equal(Decimal("0.04"), users)
    assert set(shares.values()) == {Decimal("0.01")}


def test_input_order_does_not_matter() -> None:
    users = ids(5)
    baseline = allocate_equal(Decimal("17.01"), users)
    for _ in range(10):
        shuffled = users[:]
        random.shuffle(shuffled)
        assert allocate_equal(Decimal("17.01"), shuffled) == baseline


def test_too_small_rejected() -> None:
    with pytest.raises(AllocationError) as excinfo:
        allocate_equal(Decimal("0.02"), ids(4))
    assert "too small to split equally between 4 people" in str(excinfo.value)


def test_empty_participants_rejected() -> None:
    with pytest.raises(AllocationError):
        allocate_equal(Decimal("1.00"), [])


def test_share_sum_and_bounds_randomised() -> None:
    random.seed(42)
    for _ in range(300):
        count = random.randint(1, 50)
        cents = random.randint(count, 5_000_000)
        users = ids(count)
        shares = allocate_equal(Decimal(cents) / 100, users)
        assert sum(shares.values()) == Decimal(cents) / 100
        assert all(value > 0 for value in shares.values())
        assert max(shares.values()) - min(shares.values()) <= Decimal("0.01")


def test_percentage_weights() -> None:
    users = ids(3)
    shares = allocate_weights(
        Decimal("200.00"), users, [Decimal("50"), Decimal("30"), Decimal("20")]
    )
    assert list(shares.values()) == [Decimal("100.00"), Decimal("60.00"), Decimal("40.00")]


def test_shares_weights() -> None:
    users = ids(3)
    shares = allocate_weights(
        Decimal("120.00"), users, [Decimal("1"), Decimal("2"), Decimal("3")]
    )
    assert list(shares.values()) == [Decimal("20.00"), Decimal("40.00"), Decimal("60.00")]


def test_weight_order_independence() -> None:
    users = ids(4)
    weights = [Decimal("1"), Decimal("2"), Decimal("3"), Decimal("4")]
    baseline = allocate_weights(Decimal("100.00"), users, weights)
    shuffled = list(zip(users, weights, strict=True))
    random.seed(7)
    for _ in range(10):
        random.shuffle(shuffled)
        result = allocate_weights(
            Decimal("100.00"), [u for u, _ in shuffled], [w for _, w in shuffled]
        )
        assert result == baseline


def test_zero_and_negative_weights_rejected() -> None:
    users = ids(2)
    with pytest.raises(AllocationError):
        allocate_weights(Decimal("10.00"), users, [Decimal("0"), Decimal("1")])
    with pytest.raises(AllocationError):
        allocate_weights(Decimal("10.00"), users, [Decimal("-1"), Decimal("1")])


def test_total_with_sub_cents_rejected_via_weights() -> None:
    with pytest.raises(AllocationError):
        allocate_weights(Decimal("10.005"), ids(2), [Decimal("1"), Decimal("1")])
