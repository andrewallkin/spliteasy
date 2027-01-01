"""Row-level locking used to serialise concurrent balance changes.

Every endpoint that can change balances or membership takes the same single row
lock on the group before reading balances. Because there is exactly one locked
row per group and every code path takes it in the same order, concurrent requests
(for example a Settle-page payment and a "Mark as paid") cannot both validate
against the same stale balance. The lock is held until the session commits.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.group import Group


async def lock_group(db: AsyncSession, group_id: uuid.UUID) -> None:
    """Take a ``SELECT ... FOR UPDATE`` lock on the group row."""
    await db.execute(select(Group).where(Group.id == group_id).with_for_update())
