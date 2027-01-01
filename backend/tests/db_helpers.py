"""Shared seeding helpers for endpoint tests."""

from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.group import Group
from app.models.line_item import ItemAssignment, LineItem
from app.models.manual_entry import Settlement
from app.models.receipt import Receipt
from app.models.user import User


async def seed_receipt(
    db: AsyncSession,
    group: Group,
    uploaded_by: User,
    items: list[tuple[str, str]],
    *,
    status: str = "confirmed",
    currency: str | None = "ZAR",
    paid_by: User | None = None,
) -> Receipt:
    """Create a receipt with line items directly (bypassing OCR upload)."""
    receipt = Receipt(
        group_id=group.id,
        uploaded_by=uploaded_by.id,
        status=status,
        currency=currency,
        total_amount=Decimal(str(sum(Decimal(amount) for _, amount in items))),
        nickname="Test receipt",
    )
    db.add(receipt)
    await db.flush()
    for sort_order, (description, amount) in enumerate(items):
        db.add(
            LineItem(
                receipt_id=receipt.id,
                group_id=group.id,
                description=description,
                amount=Decimal(amount),
                final_line_total=Decimal(amount),
                sort_order=sort_order,
            )
        )
    if paid_by is not None:
        receipt.paid_by_user_id = paid_by.id
    await db.commit()
    await db.refresh(receipt)
    return receipt


async def assign_full(
    db: AsyncSession, receipt: Receipt, payer: User, items: list[LineItem], user: User
) -> None:
    """Assign every item fully to ``user`` and mark the receipt assigned."""
    for item in items:
        db.add(
            ItemAssignment(
                line_item_id=item.id,
                user_id=user.id,
                share_type="full",
                share_amount=item.amount,
            )
        )
    receipt.status = "assigned"
    receipt.paid_by_user_id = payer.id
    await db.commit()


async def seed_unlinked_settlement(
    db: AsyncSession, group: Group, paid_by: User, paid_to: User, amount: str
) -> Settlement:
    settlement = Settlement(
        group_id=group.id,
        paid_by=paid_by.id,
        paid_to=paid_to.id,
        amount=Decimal(amount),
        notes="Settle page",
    )
    db.add(settlement)
    await db.commit()
    return settlement


async def get_items(db: AsyncSession, receipt: Receipt) -> list[LineItem]:
    from sqlalchemy import select

    rows = await db.scalars(
        select(LineItem).where(LineItem.receipt_id == receipt.id).order_by(LineItem.sort_order)
    )
    return list(rows.all())


async def get_assignments(db: AsyncSession, receipt: Receipt) -> list[ItemAssignment]:
    from sqlalchemy import select

    items = await get_items(db, receipt)
    ids = [item.id for item in items]
    rows = await db.scalars(
        select(ItemAssignment).where(ItemAssignment.line_item_id.in_(ids))
    )
    return list(rows)


def user_id_by_name(users: dict[str, User], name: str) -> str:
    return str(users[name].id)


def db_url_params() -> dict:
    """Connection parameters of the test database, for subprocess-based tests."""

    from conftest import TEST_DB_NAME, _test_database_url, _set_database_name

    url = _set_database_name(_test_database_url(), TEST_DB_NAME)
    from urllib.parse import parse_qs, urlsplit

    parts = urlsplit(url)
    query = parse_qs(parts.query)
    return {
        "user": parts.username or "postgres",
        "password": parts.password or "",
        "host": (query.get("host") or [parts.hostname or "localhost"])[0],
        "port": parts.port or 5432,
        "database": parts.path.lstrip("/"),
    }
