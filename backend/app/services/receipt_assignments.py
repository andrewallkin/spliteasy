"""Shared validation and allocation for receipt line-item assignments.

Both ``POST /receipts/{id}/assign`` and the atomic save in
``PUT /receipts/{id}/items`` must enforce identical rules: the payer and every
assignee must be current group members, the receipt must be in ZAR, shares must
be positive whole cents, and everything must validate before any existing row is
deleted.
"""

import uuid
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.group_member import GroupMember
from app.models.line_item import ItemAssignment
from app.schemas.receipts import ShareAssignment
from app.services.allocation import AllocationError, allocate_equal
from app.services.currency import format_currency_rejection, is_zar_code

_VALID_SHARE_TYPES = {"full", "equal"}


def _reject(msg: str) -> None:
    raise HTTPException(status_code=400, detail=msg)


async def load_member_ids(db: AsyncSession, group_id: uuid.UUID) -> set[uuid.UUID]:
    members = (await db.scalars(select(GroupMember).where(GroupMember.group_id == group_id))).all()
    return {member.user_id for member in members}


def validate_receipt_assignable(receipt_currency: str | None) -> None:
    """Reject assigning a receipt whose currency is not rand."""
    if not is_zar_code(receipt_currency):
        _reject(format_currency_rejection(receipt_currency))


def validate_payer(paid_by: uuid.UUID | None, member_ids: set[uuid.UUID]) -> uuid.UUID:
    if paid_by is None or paid_by not in member_ids:
        _reject("paid_by must be a group member")
    return paid_by


def allocate_item_shares(
    item_amount: Decimal,
    shares: list[ShareAssignment],
    member_ids: set[uuid.UUID],
    item_description: str,
) -> list[tuple[uuid.UUID, str, Decimal]]:
    """Validate one item's shares and allocate positive whole-cent amounts.

    A single ``full`` share keeps the whole item amount; two or more ``equal``
    shares are allocated with the shared largest-remainder allocator. Raises HTTP
    400 before anything is written when invalid.
    """
    if item_amount <= 0:
        _reject(
            f"Item '{item_description}' must have a positive amount before it can be assigned"
        )
    if not shares:
        _reject(f"At least one assignee is required for item '{item_description}'")
    user_ids = [share.user_id for share in shares]
    if len(set(user_ids)) != len(user_ids):
        _reject("Duplicate assignees are not allowed")
    if any(share.share_type not in _VALID_SHARE_TYPES for share in shares):
        _reject("Share type must be 'full' or 'equal'")
    if any(uid not in member_ids for uid in user_ids):
        _reject("Assigned users must be group members")
    types = {share.share_type for share in shares}
    if "full" in types and len(shares) > 1:
        _reject("A full assignment must have exactly one assignee")
    if "full" in types:
        return [(user_ids[0], "full", item_amount)]
    try:
        allocated = allocate_equal(
            item_amount, sorted(user_ids, key=lambda value: str(value))
        )
    except AllocationError as exc:
        raise HTTPException(
            status_code=400, detail=f"{exc} (item '{item_description}')"
        ) from exc
    return [(uid, "equal", amount) for uid, amount in allocated.items()]


def build_assignment_rows(
    item_id: uuid.UUID,
    allocated: list[tuple[uuid.UUID, str, Decimal]],
) -> list[ItemAssignment]:
    return [
        ItemAssignment(
            line_item_id=item_id,
            user_id=user_id,
            share_type=share_type,
            share_amount=amount,
        )
        for user_id, share_type, amount in allocated
    ]
