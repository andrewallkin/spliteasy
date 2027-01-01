"""Guards applied to any transaction that can change group balances.

Two protections live here:

1. Former members must not silently get a non-zero balance again. People leave
   with a zero balance (enforced on removal), so any later create/edit/delete that
   would reopen their balance is rejected before anything is written.
2. When a group already has Settle-page settlements (which are not linked to any
   one expense), deleting or structurally editing an expense keeps those payments
   and changes the resulting balances. Such a change needs an explicit
   confirmation; the response carries the exact before/after balances.
"""

import uuid
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.group_member import GroupMember
from app.models.manual_entry import Settlement
from app.models.user import User

DELETE_AFFECTS_CODE = "delete_affects_settled_balances"


async def has_unlinked_settlements(db: AsyncSession, group_id: uuid.UUID) -> bool:
    """True when the group has settlements that are not linked to an expense."""
    row = await db.scalar(
        select(Settlement.id)
        .where(
            Settlement.group_id == group_id,
            Settlement.manual_entry_id.is_(None),
            Settlement.receipt_id.is_(None),
        )
        .limit(1)
    )
    return row is not None


def _member_ids(members: list[GroupMember]) -> set[uuid.UUID]:
    return {member.user_id for member in members}


async def load_members(db: AsyncSession, group_id: uuid.UUID) -> list[GroupMember]:
    return (await db.scalars(select(GroupMember).where(GroupMember.group_id == group_id))).all()


def former_member_reopened_balances(
    before: dict[uuid.UUID, Decimal],
    after: dict[uuid.UUID, Decimal],
    member_ids: set[uuid.UUID],
) -> list[uuid.UUID]:
    """Users who are no longer members and would go from a zero to a non-zero balance."""
    conflicts = []
    for uid, amount in after.items():
        if uid in member_ids:
            continue
        if before.get(uid, Decimal("0.00")) == 0 and amount != 0:
            conflicts.append(uid)
    return conflicts


def raise_former_member_conflict(
    conflicts: list[uuid.UUID], name_map: dict[uuid.UUID, str]
) -> None:
    if not conflicts:
        return
    names = ", ".join(name_map.get(uid, "A former member") for uid in conflicts)
    raise HTTPException(
        status_code=409,
        detail=(
            "This change would give a balance to a former member: "
            f"{names}. They must rejoin the group first."
        ),
    )


def _money(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01')):.2f}"


def raise_balance_change_unconfirmed(
    before: dict[uuid.UUID, Decimal],
    after: dict[uuid.UUID, Decimal],
    has_unlinked: bool,
    confirmed: bool,
    name_map: dict[uuid.UUID, str],
) -> None:
    """Reject unconfirmed changes to balances in groups with unlinked settlements."""
    changed = {
        uid: (before.get(uid, Decimal("0.00")), amount)
        for uid, amount in after.items()
        if before.get(uid, Decimal("0.00")) != amount
    }
    if not changed or not has_unlinked or confirmed:
        return
    display_names: dict[uuid.UUID, str] = {}
    for uid in changed:
        display_names[uid] = name_map.get(uid, "Unknown")
    raise HTTPException(
        status_code=409,
        detail={
            "code": DELETE_AFFECTS_CODE,
            "message": "This group has recorded settlements. This change keeps those "
            "payments and may change balances.",
            "changes": [
                {
                    "user_id": str(uid),
                    "display_name": display_names[uid],
                    "before": _money(before_value),
                    "after": _money(after_value),
                }
                for uid, (before_value, after_value) in changed.items()
            ],
        },
    )


async def member_display_names(
    db: AsyncSession, user_ids: list[uuid.UUID]
) -> dict[uuid.UUID, str]:
    rows = (await db.scalars(select(User).where(User.id.in_(user_ids)))).all() if user_ids else []
    return {user.id: user.display_name for user in rows}
