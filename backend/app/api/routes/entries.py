import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_group_member
from app.db.session import get_db
from app.models.manual_entry import ManualEntry, ManualEntrySplit, Settlement
from app.models.user import User
from app.schemas.entries import (
    ManualEntryCreateRequest,
    ManualEntryDetailOut,
    ManualEntryOut,
    ManualEntrySplitOut,
    ManualEntryUpdateRequest,
    ManualSplit,
    MarkPaidRequest,
    SettlementCreateRequest,
    SettlementOut,
)
from app.services.allocation import (
    AllocationError,
    allocate_equal,
    allocate_weights,
    format_rand,
)
from app.services.balance_guard import (
    former_member_reopened_balances,
    has_unlinked_settlements,
    load_members,
    member_display_names,
    raise_balance_change_unconfirmed,
    raise_former_member_conflict,
)
from app.services.balances import compute_group_balances
from app.services.group_lock import lock_group
from app.services.mark_paid import (
    build_entry_split_outs,
    create_entry_mark_paid,
    delete_entry_mark_paid,
    entry_has_linked_settlements,
    entry_mark_paid_flags,
    get_paid_map,
)

router = APIRouter(prefix="/groups/{group_id}", tags=["entries"])

SUPPORTED_SPLIT_TYPES = {"equal", "full", "percentage", "exact", "shares"}


def _normalize_split_type(value: str) -> str:
    split_type = value.strip().lower()
    if split_type not in SUPPORTED_SPLIT_TYPES:
        raise HTTPException(status_code=400, detail="Unsupported split_type")
    return split_type


def _reject_fields_not_of_type(
    splits: list[ManualSplit], allowed: set[str], split_type: str
) -> None:
    """Fields that do not belong to the chosen split type are rejected."""
    for split in splits:
        provided = {
            name
            for name, value in (
                ("percentage", split.percentage),
                ("amount", split.amount),
                ("weight", split.weight),
            )
            if value is not None
        }
        unexpected = provided - allowed
        if unexpected:
            raise HTTPException(
                status_code=400,
                detail=f"{', '.join(sorted(unexpected))} is not used for {split_type} splits",
            )


def _check_split_users(
    splits: list[ManualSplit],
    member_ids: set[uuid.UUID],
    preserved_participants: set[uuid.UUID] | None = None,
) -> None:
    if not splits:
        raise HTTPException(status_code=400, detail="At least one user must be selected")
    user_ids = [split.user_id for split in splits]
    # When preserving stored participants, departed members are tolerated: the
    # former-member balance guard decides whether the change is allowed.
    unknown = [
        uid
        for uid in user_ids
        if uid not in member_ids
        and (preserved_participants is None or uid not in preserved_participants)
    ]
    if unknown:
        raise HTTPException(status_code=400, detail="Split users must be group members")
    if len(set(user_ids)) != len(user_ids):
        raise HTTPException(status_code=400, detail="Duplicate split users are not allowed")


def _reject_zero_share(
    shares: dict[uuid.UUID, Decimal], description: str | None = None
) -> None:
    for uid, amount in shares.items():
        if amount == 0:
            target = f" for {description}" if description else ""
            raise HTTPException(
                status_code=400,
                detail=(
                    "This split would give one participant R0.00"
                    f"{target} ({uid}). Remove them from the split or increase the amount."
                ),
            )


def _build_split_rows(
    total_amount: Decimal,
    split_type: str,
    paid_by: uuid.UUID,
    splits: list[ManualSplit],
    member_ids: set[uuid.UUID],
    preserved_participants: set[uuid.UUID] | None = None,
) -> list[dict[str, uuid.UUID | Decimal | None]]:
    if total_amount <= 0:
        raise HTTPException(status_code=400, detail="Amount must be positive")
    if paid_by not in member_ids:
        raise HTTPException(status_code=400, detail="paid_by must be a group member")

    if split_type == "equal":
        _reject_fields_not_of_type(splits, set(), split_type)
        # A non-empty splits list is an "custom equal" among the listed users only;
        # an empty list (or omitted) means all current members.
        if splits:
            _check_split_users(splits, member_ids, preserved_participants)
            target_ids = {split.user_id for split in splits}
        else:
            target_ids = member_ids
        try:
            shares = allocate_equal(total_amount, sorted(target_ids, key=lambda value: str(value)))
        except AllocationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return [
            {"user_id": uid, "amount": amount, "percentage": None, "weight": None}
            for uid, amount in shares.items()
        ]

    if split_type == "full":
        _reject_fields_not_of_type(splits, set(), split_type)
        if len(splits) != 1:
            raise HTTPException(status_code=400, detail="Full split requires one split target")
        _check_split_users(splits, member_ids, preserved_participants)
        owe_user = splits[0].user_id
        if owe_user == paid_by:
            raise HTTPException(status_code=400, detail="Payer cannot owe themselves")
        return [
            {"user_id": owe_user, "amount": total_amount, "percentage": None, "weight": None},
        ]

    if split_type == "percentage":
        _reject_fields_not_of_type(splits, {"percentage"}, split_type)
        _check_split_users(splits, member_ids, preserved_participants)
        if any(split.percentage is None for split in splits):
            raise HTTPException(status_code=400, detail="Percentage split requires a percentage per user")
        total_percentage = sum(split.percentage for split in splits)
        if total_percentage != Decimal("100"):
            raise HTTPException(status_code=400, detail="Percentage must equal 100")
        included = [split for split in splits if split.percentage != 0]
        if not included:
            raise HTTPException(status_code=400, detail="Percentage split requires a percentage per user")
        included = sorted(included, key=lambda split: str(split.user_id))
        try:
            shares = allocate_weights(
                total_amount,
                [split.user_id for split in included],
                [split.percentage for split in included],
            )
        except AllocationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _reject_zero_share(shares)
        return [
            {
                "user_id": split.user_id,
                "amount": shares[split.user_id],
                "percentage": split.percentage,
                "weight": None,
            }
            for split in included
        ]

    if split_type == "exact":
        _reject_fields_not_of_type(splits, {"amount"}, split_type)
        _check_split_users(splits, member_ids, preserved_participants)
        if any(split.amount is None for split in splits):
            raise HTTPException(status_code=400, detail="Exact split requires an amount per user")
        if any(split.amount <= 0 for split in splits):
            raise HTTPException(status_code=400, detail="Each split amount must be positive")
        total_given = sum(split.amount for split in splits)
        if total_given != total_amount:
            difference = abs(total_given - total_amount)
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Split amounts total {format_rand(total_given)}, which differs from "
                    f"the expense total {format_rand(total_amount)} by {format_rand(difference)}"
                ),
            )
        return [
            {"user_id": split.user_id, "amount": split.amount, "percentage": None, "weight": None}
            for split in splits
        ]

    if split_type == "shares":
        _reject_fields_not_of_type(splits, {"weight"}, split_type)
        _check_split_users(splits, member_ids, preserved_participants)
        if any(split.weight is None for split in splits):
            raise HTTPException(status_code=400, detail="Shares split requires a weight per user")
        ordered = sorted(splits, key=lambda split: str(split.user_id))
        try:
            shares = allocate_weights(
                total_amount,
                [split.user_id for split in ordered],
                [split.weight for split in ordered],
            )
        except AllocationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _reject_zero_share(shares)
        return [
            {
                "user_id": split.user_id,
                "amount": shares[split.user_id],
                "percentage": None,
                "weight": split.weight,
            }
            for split in ordered
        ]

    raise HTTPException(status_code=400, detail="Unsupported split_type")


async def _get_entry_for_group(
    db: AsyncSession, group_id: uuid.UUID, entry_id: uuid.UUID
) -> ManualEntry:
    entry = await db.get(ManualEntry, entry_id)
    if not entry or entry.group_id != group_id:
        raise HTTPException(status_code=404, detail="Entry not found")
    return entry


async def _get_entry_splits(db: AsyncSession, entry_id: uuid.UUID) -> list[ManualEntrySplit]:
    return (
        await db.scalars(
            select(ManualEntrySplit)
            .where(ManualEntrySplit.manual_entry_id == entry_id)
            .order_by(ManualEntrySplit.created_at.asc(), ManualEntrySplit.user_id.asc())
        )
    ).all()


def _stored_split_type(entry: ManualEntry) -> str:
    return entry.split_type.value if hasattr(entry.split_type, "value") else str(entry.split_type)


def _serialize_entry_detail(
    entry: ManualEntry,
    splits: list[ManualEntrySplit],
    paid_map: dict | None = None,
    current_user_id: uuid.UUID | None = None,
    balances: dict[uuid.UUID, Decimal] | None = None,
) -> ManualEntryDetailOut:
    if paid_map is None:
        paid_map = {}
    split_lines = build_entry_split_outs(entry, splits, paid_map)
    can_mark_paid = False
    my_share_amount = None
    mark_paid_amount = None
    if current_user_id is not None:
        can_mark_paid, my_share_amount, mark_paid_amount = entry_mark_paid_flags(
            entry, splits, current_user_id, paid_map, balances
        )
    return ManualEntryDetailOut(
        id=entry.id,
        group_id=entry.group_id,
        created_by=entry.created_by,
        description=entry.description,
        total_amount=entry.total_amount,
        split_type=_stored_split_type(entry),
        created_at=entry.created_at,
        splits=[
            ManualEntrySplitOut(
                user_id=line["user_id"],
                amount=line["amount"],
                percentage=line["percentage"],
                weight=next(
                    (split.weight for split in splits if split.user_id == line["user_id"]),
                    None,
                ),
                is_paid=line["is_paid"],
                paid_at=line["paid_at"],
            )
            for line in split_lines
        ],
        can_mark_paid=can_mark_paid,
        my_share_amount=my_share_amount,
        mark_paid_amount=mark_paid_amount,
    )


def _rows_match_stored(
    payload: list[ManualSplit], stored: list[ManualEntrySplit]
) -> bool:
    """Whether supplied splits are semantically identical to the stored rows."""
    if len(payload) != len(stored):
        return False
    stored_by_user = {split.user_id: split for split in stored}
    for split in payload:
        stored_split = stored_by_user.get(split.user_id)
        if stored_split is None:
            return False
        if split.percentage is not None and split.percentage != stored_split.percentage:
            return False
        if split.amount is not None and split.amount != stored_split.amount:
            return False
        if split.weight is not None and split.weight != stored_split.weight:
            return False
    return True


@router.post("/entries", response_model=ManualEntryOut, status_code=201)
async def create_entry(
    group_id: uuid.UUID,
    payload: ManualEntryCreateRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await require_group_member(group_id, user, db)
    await lock_group(db, group_id)
    members = await load_members(db, group_id)
    member_ids = {member.user_id for member in members}
    before = await compute_group_balances(db, group_id)
    split_type = _normalize_split_type(payload.split_type)
    split_rows = _build_split_rows(
        total_amount=payload.total_amount,
        split_type=split_type,
        paid_by=payload.paid_by,
        splits=payload.splits,
        member_ids=member_ids,
    )

    entry = ManualEntry(
        group_id=group_id,
        created_by=payload.paid_by,
        description=payload.description.strip(),
        total_amount=payload.total_amount,
        split_type=split_type,
    )
    db.add(entry)
    await db.flush()

    for split in split_rows:
        db.add(
            ManualEntrySplit(
                manual_entry_id=entry.id,
                user_id=split["user_id"],
                amount=split["amount"],
                percentage=split["percentage"],
                weight=split["weight"],
            )
        )
    await db.flush()

    after = await compute_group_balances(db, group_id)
    name_map = await member_display_names(db, list(after))
    raise_former_member_conflict(
        former_member_reopened_balances(before, after, member_ids), name_map
    )

    await db.commit()
    await db.refresh(entry)
    return ManualEntryOut.model_validate(entry)


@router.get("/entries", response_model=list[ManualEntryOut])
async def list_entries(
    group_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await require_group_member(group_id, user, db)
    rows = (
        await db.scalars(
            select(ManualEntry)
            .where(ManualEntry.group_id == group_id)
            .order_by(ManualEntry.created_at.desc())
        )
    ).all()
    return [ManualEntryOut.model_validate(row) for row in rows]


@router.get("/entries/{entry_id}", response_model=ManualEntryDetailOut)
async def get_entry(
    group_id: uuid.UUID,
    entry_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await require_group_member(group_id, user, db)
    entry = await _get_entry_for_group(db, group_id, entry_id)
    splits = await _get_entry_splits(db, entry.id)
    paid_map = await get_paid_map(db, entry_ids=[entry.id])
    balances = await compute_group_balances(db, group_id)
    return _serialize_entry_detail(entry, splits, paid_map, user.id, balances)


@router.patch("/entries/{entry_id}", response_model=ManualEntryDetailOut)
async def update_entry(
    group_id: uuid.UUID,
    entry_id: uuid.UUID,
    payload: ManualEntryUpdateRequest,
    confirm_balance_change: bool = False,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await require_group_member(group_id, user, db)
    entry = await _get_entry_for_group(db, group_id, entry_id)
    existing_splits = await _get_entry_splits(db, entry.id)
    linked_settlements = await entry_has_linked_settlements(db, entry.id)

    stored_type = _stored_split_type(entry)
    structural_supplied = any(
        value is not None
        for value in (payload.total_amount, payload.paid_by, payload.split_type, payload.splits)
    )

    if payload.description is not None:
        new_description = payload.description.strip()
    else:
        new_description = entry.description

    # Metadata-only edits (no structural fields, or values identical to the stored
    # ones) only touch the description and never re-round historical rows.
    if not structural_supplied or _rows_match_stored_payload(
        payload, entry, existing_splits, stored_type
    ):
        if structural_supplied and linked_settlements:
            raise HTTPException(
                status_code=409,
                detail="Cannot change splits or amounts after someone marked this expense as paid",
            )
        entry.description = new_description
        await db.commit()
        await db.refresh(entry)
        paid_map = await get_paid_map(db, entry_ids=[entry.id])
        balances = await compute_group_balances(db, group_id)
        return _serialize_entry_detail(entry, existing_splits, paid_map, user.id, balances)

    if linked_settlements:
        raise HTTPException(
            status_code=409,
            detail="Cannot change splits or amounts after someone marked this expense as paid",
        )

    await lock_group(db, group_id)
    members = await load_members(db, group_id)
    member_ids = {member.user_id for member in members}
    before = await compute_group_balances(db, group_id)
    # Re-check under the lock: a concurrent mark-as-paid may have committed
    # between the first check and the lock.
    if await entry_has_linked_settlements(db, entry.id):
        raise HTTPException(
            status_code=409,
            detail="Cannot change splits or amounts after someone marked this expense as paid",
        )

    split_type = _normalize_split_type(
        payload.split_type if payload.split_type is not None else stored_type
    )
    total_amount = payload.total_amount if payload.total_amount is not None else entry.total_amount
    paid_by = payload.paid_by if payload.paid_by is not None else entry.created_by

    splits_payload = _resolve_update_splits(
        payload=payload,
        split_type=split_type,
        stored_type=stored_type,
        existing_splits=existing_splits,
        total_amount=total_amount,
    )

    split_rows = _build_split_rows(
        total_amount=total_amount,
        split_type=split_type,
        paid_by=paid_by,
        splits=splits_payload,
        member_ids=member_ids,
        # When the frontend omits splits it is preserving the original
        # participants (which may include departed members).
        preserved_participants=(
            {split.user_id for split in existing_splits}
            if payload.splits is None
            else None
        ),
    )

    entry.description = new_description
    entry.total_amount = total_amount
    entry.created_by = paid_by
    entry.split_type = split_type

    await db.execute(delete(ManualEntrySplit).where(ManualEntrySplit.manual_entry_id == entry.id))
    for split in split_rows:
        db.add(
            ManualEntrySplit(
                manual_entry_id=entry.id,
                user_id=split["user_id"],
                amount=split["amount"],
                percentage=split["percentage"],
                weight=split["weight"],
            )
        )
    await db.flush()

    after = await compute_group_balances(db, group_id)
    name_map = await member_display_names(db, list(after))
    raise_former_member_conflict(
        former_member_reopened_balances(before, after, member_ids), name_map
    )
    raise_balance_change_unconfirmed(
        before,
        after,
        await has_unlinked_settlements(db, group_id),
        confirm_balance_change,
        name_map,
    )

    await db.commit()
    await db.refresh(entry)
    updated_splits = await _get_entry_splits(db, entry.id)
    paid_map = await get_paid_map(db, entry_ids=[entry.id])
    balances = await compute_group_balances(db, group_id)
    return _serialize_entry_detail(entry, updated_splits, paid_map, user.id, balances)


def _rows_match_stored_payload(
    payload: ManualEntryUpdateRequest,
    entry: ManualEntry,
    existing_splits: list[ManualEntrySplit],
    stored_type: str,
) -> bool:
    """Whether every supplied structural value equals the stored one."""
    if payload.total_amount is not None and payload.total_amount != entry.total_amount:
        return False
    if payload.paid_by is not None and payload.paid_by != entry.created_by:
        return False
    if payload.split_type is not None and _normalize_split_type(payload.split_type) != stored_type:
        return False
    if payload.splits is not None:
        supplied_type = (
            _normalize_split_type(payload.split_type)
            if payload.split_type is not None
            else stored_type
        )
        if supplied_type != stored_type:
            return False
        if not _rows_match_stored(payload.splits, existing_splits):
            return False
    return True


def _resolve_update_splits(
    payload: ManualEntryUpdateRequest,
    split_type: str,
    stored_type: str,
    existing_splits: list[ManualEntrySplit],
    total_amount: Decimal,
) -> list[ManualSplit]:
    """Work out the splits for a structural update.

    - ``splits`` given non-empty: replace with those participants.
    - ``splits`` given as ``[]`` on an equal split: intentionally all current members
      (handled by ``_build_split_rows``).
    - ``splits`` omitted: preserve the existing participants (and their percentages,
      amounts or weights where the chosen type needs them).
    """
    if payload.splits is not None:
        if payload.splits == [] and split_type != "equal":
            raise HTTPException(status_code=400, detail="At least one user must be selected")
        return payload.splits

    if not existing_splits:
        return [] if split_type == "equal" else []

    if split_type == "equal":
        # Preserve the original participants even for equal splits.
        return [ManualSplit(user_id=split.user_id) for split in existing_splits]

    if split_type == "full":
        return [ManualSplit(user_id=existing_splits[0].user_id)]

    if split_type == stored_type:
        if split_type == "percentage":
            if any(split.percentage is None for split in existing_splits):
                raise HTTPException(
                    status_code=400,
                    detail="Stored percentages are incomplete; supply splits to update this expense",
                )
            return [
                ManualSplit(user_id=split.user_id, percentage=split.percentage)
                for split in existing_splits
            ]
        if split_type == "exact":
            # Reuse the stored amounts while they still add up to the (possibly
            # unchanged) total; only require new splits when they don't match.
            stored_total = sum(split.amount for split in existing_splits)
            if stored_total == total_amount:
                return [
                    ManualSplit(user_id=split.user_id, amount=split.amount)
                    for split in existing_splits
                ]
            raise HTTPException(
                status_code=400,
                detail="Stored exact amounts no longer match the new total; supply splits to update this expense",
            )
        if split_type == "shares":
            if any(split.weight is None for split in existing_splits):
                raise HTTPException(
                    status_code=400,
                    detail="Stored weights are incomplete; supply splits to update this expense",
                )
            return [
                ManualSplit(user_id=split.user_id, weight=split.weight)
                for split in existing_splits
            ]

    # Switching split type: reuse stored data only where it is sufficient.
    if split_type == "percentage" and all(
        split.percentage is not None for split in existing_splits
    ):
        return [
            ManualSplit(user_id=split.user_id, percentage=split.percentage)
            for split in existing_splits
        ]
    if split_type == "shares" and all(split.weight is not None for split in existing_splits):
        return [
            ManualSplit(user_id=split.user_id, weight=split.weight)
            for split in existing_splits
        ]
    if split_type == "equal":
        return [ManualSplit(user_id=split.user_id) for split in existing_splits]
    raise HTTPException(
        status_code=400,
        detail=f"Switching to a {split_type} split requires splits to be supplied",
    )


@router.post("/entries/{entry_id}/mark-paid", response_model=ManualEntryDetailOut)
async def mark_entry_paid(
    group_id: uuid.UUID,
    entry_id: uuid.UUID,
    payload: MarkPaidRequest | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await require_group_member(group_id, user, db)
    entry = await _get_entry_for_group(db, group_id, entry_id)
    splits = await _get_entry_splits(db, entry.id)
    await lock_group(db, group_id)
    balances = await compute_group_balances(db, group_id)
    expected = payload.expected_amount if payload else None
    await create_entry_mark_paid(db, group_id, entry, splits, user.id, balances, expected)
    paid_map = await get_paid_map(db, entry_ids=[entry.id])
    balances = await compute_group_balances(db, group_id)
    return _serialize_entry_detail(entry, splits, paid_map, user.id, balances)


@router.delete("/entries/{entry_id}/mark-paid", response_model=ManualEntryDetailOut)
async def unmark_entry_paid(
    group_id: uuid.UUID,
    entry_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await require_group_member(group_id, user, db)
    entry = await _get_entry_for_group(db, group_id, entry_id)
    splits = await _get_entry_splits(db, entry.id)
    await lock_group(db, group_id)
    before = await compute_group_balances(db, group_id)
    await delete_entry_mark_paid(db, group_id, entry, user.id)
    await db.flush()
    after = await compute_group_balances(db, group_id)
    members = await load_members(db, group_id)
    name_map = await member_display_names(db, list(after))
    raise_former_member_conflict(
        former_member_reopened_balances(before, after, {m.user_id for m in members}), name_map
    )
    await db.commit()
    paid_map = await get_paid_map(db, entry_ids=[entry.id])
    balances = await compute_group_balances(db, group_id)
    return _serialize_entry_detail(entry, splits, paid_map, user.id, balances)


@router.delete("/entries/{entry_id}", status_code=204)
async def delete_entry(
    group_id: uuid.UUID,
    entry_id: uuid.UUID,
    confirm_balance_change: bool = False,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await require_group_member(group_id, user, db)
    entry = await _get_entry_for_group(db, group_id, entry_id)
    await lock_group(db, group_id)
    before = await compute_group_balances(db, group_id)
    after = await compute_group_balances(db, group_id, exclude_entry_ids={entry.id})
    members = await load_members(db, group_id)
    name_map = await member_display_names(db, list(after))
    raise_former_member_conflict(
        former_member_reopened_balances(before, after, {m.user_id for m in members}), name_map
    )
    raise_balance_change_unconfirmed(
        before,
        after,
        await has_unlinked_settlements(db, group_id),
        confirm_balance_change,
        name_map,
    )
    await db.delete(entry)
    await db.commit()
    return None


@router.post("/settlements", response_model=SettlementOut, status_code=201)
async def create_settlement(
    group_id: uuid.UUID,
    payload: SettlementCreateRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await require_group_member(group_id, user, db)
    await lock_group(db, group_id)
    before = await compute_group_balances(db, group_id)
    if payload.amount <= 0:
        raise HTTPException(status_code=400, detail="Amount must be positive")
    if payload.paid_by == payload.paid_to:
        raise HTTPException(status_code=400, detail="paid_by and paid_to must differ")
    if payload.paid_by not in before or payload.paid_to not in before:
        raise HTTPException(status_code=400, detail="Users must be members")
    # paid_by should be debtor (negative), paid_to creditor (positive)
    if before[payload.paid_by] >= 0 or before[payload.paid_to] <= 0:
        raise HTTPException(status_code=400, detail="Settlement direction does not match balance")
    if payload.amount > abs(before[payload.paid_by]):
        raise HTTPException(
            status_code=400, detail="Settlement amount exceeds outstanding balance"
        )
    if payload.amount > before[payload.paid_to]:
        raise HTTPException(
            status_code=400,
            detail="Settlement amount exceeds the amount owed to the receiver",
        )

    settlement = Settlement(
        group_id=group_id,
        paid_by=payload.paid_by,
        paid_to=payload.paid_to,
        amount=payload.amount,
        notes=payload.notes,
    )
    db.add(settlement)
    await db.flush()

    after = await compute_group_balances(db, group_id)
    name_map = await member_display_names(db, list(after))
    raise_former_member_conflict(
        former_member_reopened_balances(
            before, after, {m.user_id for m in await load_members(db, group_id)}
        ),
        name_map,
    )

    await db.commit()
    await db.refresh(settlement)
    return SettlementOut.model_validate(settlement)


@router.get("/settlements", response_model=list[SettlementOut])
async def list_settlements(
    group_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await require_group_member(group_id, user, db)
    rows = (
        await db.scalars(
            select(Settlement)
            .where(Settlement.group_id == group_id)
            .order_by(Settlement.settled_at.desc())
        )
    ).all()
    return [SettlementOut.model_validate(row) for row in rows]
