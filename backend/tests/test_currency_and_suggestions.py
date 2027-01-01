"""Unit tests for currency helpers and deterministic settlement suggestions."""

import uuid
from decimal import Decimal

from app.services.balances import accumulate_group_balances, compute_suggested_settlements
from app.services.currency import (
    format_currency_rejection,
    is_zar_code,
    normalize_currency,
    normalize_currency_strict,
)


def test_is_zar_code() -> None:
    assert is_zar_code("ZAR")
    assert is_zar_code("R")
    assert is_zar_code("rand")
    assert is_zar_code("RANDS")
    assert is_zar_code(None)  # legacy receipts had no currency
    assert is_zar_code("")
    assert is_zar_code("  ")
    assert not is_zar_code("USD")
    assert not is_zar_code("EUR")


def test_normalize_currency_unchanged_for_ocr() -> None:
    assert normalize_currency("R") == "ZAR"
    assert normalize_currency("usd") == "USD"
    assert normalize_currency(None) == "ZAR"
    assert normalize_currency("garbage") == "ZAR"  # lenient OCR fallback


def test_normalize_currency_strict() -> None:
    assert normalize_currency_strict("zar") == "ZAR"
    assert normalize_currency_strict("R") == "ZAR"
    assert normalize_currency_strict("USD") == "USD"
    for bad in ("dollars", "US DOLLARS", "d"):
        try:
            normalize_currency_strict(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{bad} should be rejected")


def test_format_currency_rejection() -> None:
    assert "USD" in format_currency_rejection("USD")
    assert "ZAR" in format_currency_rejection(None)


def _receipt(receipt_id, group_id, payer, currency, status="assigned"):
    from app.models.receipt import Receipt

    return Receipt(
        id=receipt_id,
        group_id=group_id,
        uploaded_by=payer,
        paid_by_user_id=payer,
        status=status,
        currency=currency,
    )


def test_accumulate_skips_foreign_currency_receipts() -> None:
    payer, debtor = uuid.uuid4(), uuid.uuid4()
    group_id = uuid.uuid4()
    receipt = _receipt(uuid.uuid4(), group_id, payer, "USD")
    from app.models.line_item import ItemAssignment, LineItem

    item = LineItem(
        id=uuid.uuid4(),
        receipt_id=receipt.id,
        group_id=group_id,
        description="Item",
        amount=Decimal("100.00"),
    )
    assignment = ItemAssignment(
        id=uuid.uuid4(),
        line_item_id=item.id,
        user_id=debtor,
        share_type="full",
        share_amount=Decimal("100.00"),
    )
    totals = accumulate_group_balances(
        member_ids=[payer, debtor],
        receipts=[receipt],
        line_items=[item],
        assignments=[assignment],
        entries=[],
        splits=[],
        settlements=[],
    )
    assert totals[payer] == Decimal("0.00")
    assert totals[debtor] == Decimal("0.00")


def test_suggestions_are_deterministic_with_tied_balances() -> None:
    ordered = {uuid.uuid5(uuid.NAMESPACE_DNS, name): amount for name, amount in [
        ("a", Decimal("10.00")),
        ("b", Decimal("10.00")),
        ("c", Decimal("-10.00")),
        ("d", Decimal("-10.00")),
    ]}
    for _ in range(20):
        items = list(ordered.items())
        random_order = dict(sorted(items, key=lambda kv: uuid.uuid4()))
        assert compute_suggested_settlements(random_order) == compute_suggested_settlements(ordered)


def test_suggestions_order_by_amount_then_id() -> None:
    a, b = uuid.uuid5(uuid.NAMESPACE_DNS, "a"), uuid.uuid5(uuid.NAMESPACE_DNS, "b")
    c = uuid.uuid5(uuid.NAMESPACE_DNS, "c")
    balances = {a: Decimal("5.00"), b: Decimal("10.00"), c: Decimal("-15.00")}
    transfers = compute_suggested_settlements(balances)
    # Larger creditor first: c pays b 10, then c pays a 5.
    assert transfers[0]["to_user_id"] == b
    assert transfers[1]["to_user_id"] == a


def test_zero_balances_excluded_from_suggestions() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    transfers = compute_suggested_settlements({a: Decimal("0.00"), b: Decimal("0.00")})
    assert transfers == []
