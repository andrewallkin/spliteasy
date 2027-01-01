import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.group_member import GroupMember
from app.models.line_item import ItemAssignment, LineItem
from app.models.manual_entry import ManualEntry, ManualEntrySplit, Settlement
from app.models.receipt import Receipt
from app.services.currency import is_zar_code


def accumulate_group_balances(
    member_ids: Iterable[uuid.UUID],
    receipts: Sequence[Receipt],
    line_items: Sequence[LineItem],
    assignments: Sequence[ItemAssignment],
    entries: Sequence[ManualEntry],
    splits: Sequence[ManualEntrySplit],
    settlements: Sequence[Settlement],
) -> dict[uuid.UUID, Decimal]:
    totals: dict[uuid.UUID, Decimal] = defaultdict(lambda: Decimal("0.00"))
    for member_id in member_ids:
        totals[member_id] = Decimal("0.00")

    items_by_receipt: dict[uuid.UUID, list[LineItem]] = defaultdict(list)
    for item in line_items:
        if item.receipt_id is not None:
            items_by_receipt[item.receipt_id].append(item)

    assignments_by_item: dict[uuid.UUID, list[ItemAssignment]] = defaultdict(list)
    for assignment in assignments:
        assignments_by_item[assignment.line_item_id].append(assignment)

    for receipt in receipts:
        status = receipt.status.value if hasattr(receipt.status, "value") else str(receipt.status)
        if status != "assigned":
            continue
        if not is_zar_code(receipt.currency):
            # Foreign-currency receipts are excluded from ZAR balances; they show
            # up in GroupBalanceResponse.excluded_receipts instead.
            continue
        payer_id = receipt.paid_by_user_id or receipt.uploaded_by
        for item in items_by_receipt.get(receipt.id, []):
            for assignment in assignments_by_item.get(item.id, []):
                if assignment.user_id != payer_id:
                    totals[assignment.user_id] -= Decimal(str(assignment.share_amount))
                    totals[payer_id] += Decimal(str(assignment.share_amount))

    splits_by_entry: dict[uuid.UUID, list[ManualEntrySplit]] = defaultdict(list)
    for split in splits:
        splits_by_entry[split.manual_entry_id].append(split)

    for entry in entries:
        for split in splits_by_entry.get(entry.id, []):
            if split.user_id != entry.created_by:
                totals[split.user_id] -= Decimal(str(split.amount))
                totals[entry.created_by] += Decimal(str(split.amount))

    for settlement in settlements:
        amount = Decimal(str(settlement.amount))
        totals[settlement.paid_by] += amount
        totals[settlement.paid_to] -= amount

    return totals


async def compute_group_balances(
    db: AsyncSession,
    group_id: uuid.UUID,
    exclude_entry_ids: set[uuid.UUID] | None = None,
    exclude_receipt_ids: set[uuid.UUID] | None = None,
) -> dict[uuid.UUID, Decimal]:
    members = (
        await db.scalars(
            select(GroupMember)
            .where(GroupMember.group_id == group_id)
            .order_by(GroupMember.joined_at.asc(), GroupMember.user_id.asc())
        )
    ).all()
    member_ids = [member.user_id for member in members]

    exclude_entry_ids = exclude_entry_ids or set()
    exclude_receipt_ids = exclude_receipt_ids or set()

    receipts = (await db.scalars(select(Receipt).where(Receipt.group_id == group_id))).all()
    receipts = [receipt for receipt in receipts if receipt.id not in exclude_receipt_ids]
    receipt_ids = [receipt.id for receipt in receipts]
    line_items = (
        (await db.scalars(select(LineItem).where(LineItem.receipt_id.in_(receipt_ids)))).all()
        if receipt_ids
        else []
    )
    line_item_ids = [item.id for item in line_items]
    assignments = (
        (
            await db.scalars(
                select(ItemAssignment).where(ItemAssignment.line_item_id.in_(line_item_ids))
            )
        ).all()
        if line_item_ids
        else []
    )

    entries = (await db.scalars(select(ManualEntry).where(ManualEntry.group_id == group_id))).all()
    entries = [entry for entry in entries if entry.id not in exclude_entry_ids]
    entry_ids = [entry.id for entry in entries]
    splits = (
        (
            await db.scalars(
                select(ManualEntrySplit).where(ManualEntrySplit.manual_entry_id.in_(entry_ids))
            )
        ).all()
        if entry_ids
        else []
    )
    settlements = (
        await db.scalars(select(Settlement).where(Settlement.group_id == group_id))
    ).all()
    settlements = [
        settlement
        for settlement in settlements
        if not (
            settlement.manual_entry_id in exclude_entry_ids
            or settlement.receipt_id in exclude_receipt_ids
        )
    ]

    return accumulate_group_balances(
        member_ids=member_ids,
        receipts=receipts,
        line_items=line_items,
        assignments=assignments,
        entries=entries,
        splits=splits,
        settlements=settlements,
    )


def compute_suggested_settlements(
    balances: dict[uuid.UUID, Decimal],
) -> list[dict[str, uuid.UUID | Decimal]]:
    """Greedy settle-up transfers: at most N-1 of them, always settling everyone.

    Repeatedly transfers the smaller of a debtor's debt and a creditor's credit,
    which brings at least one person to zero each round. This is not guaranteed to
    be the absolute minimum number of transfers (that problem is NP-hard), but it
    always settles everyone with at most N-1 transfers.
    """
    debtors: list[list] = []  # [user_id, abs_amount]
    creditors: list[list] = []  # [user_id, amount]

    for uid, amount in balances.items():
        if amount < 0:
            debtors.append([uid, abs(amount)])
        elif amount > 0:
            creditors.append([uid, amount])

    # Sort descending by amount, ties broken by user id so identical balances
    # always produce identical suggestions regardless of database row order.
    debtors.sort(key=lambda x: (-x[1], str(x[0])))
    creditors.sort(key=lambda x: (-x[1], str(x[0])))

    transfers: list[dict[str, uuid.UUID | Decimal]] = []
    di, ci = 0, 0
    while di < len(debtors) and ci < len(creditors):
        d_id, d_amt = debtors[di]
        c_id, c_amt = creditors[ci]
        transfer = min(d_amt, c_amt)
        if transfer > 0:
            transfers.append({
                "from_user_id": d_id,
                "to_user_id": c_id,
                "amount": transfer,
            })
        debtors[di][1] -= transfer
        creditors[ci][1] -= transfer
        if debtors[di][1] == 0:
            di += 1
        if creditors[ci][1] == 0:
            ci += 1

    return transfers
