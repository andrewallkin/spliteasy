import asyncio
import base64
import uuid
from decimal import ROUND_HALF_UP, Decimal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_group_member
from app.config import get_settings
from app.db.session import get_db
from app.models.enums import ShareType
from app.models.group_member import GroupMember
from app.models.line_item import ItemAssignment, LineItem
from app.models.receipt import Receipt, effective_receipt_image_paths
from app.models.user import User
from app.schemas.entries import MarkPaidRequest
from app.schemas.receipts import (
    OCRLineItemOut,
    ReceiptAssignRequest,
    ReceiptItemAssignmentOut,
    ReceiptOut,
    ReceiptPatchRequest,
    ReceiptShareLineOut,
    ReceiptShareOut,
    ReceiptUpdateItemsRequest,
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
from app.services.currency import is_zar_code, normalize_currency_strict
from app.services.gcs import GCSService, get_gcs_service
from app.services.group_lock import lock_group
from app.services.mark_paid import (
    build_receipt_share_lines,
    create_receipt_mark_paid,
    delete_receipt_mark_paid,
    get_paid_map,
    get_receipt_share_totals,
    receipt_has_linked_settlements,
    receipt_mark_paid_flags,
)
from app.services.ocr import extract_receipt_items, image_bytes_to_jpeg_bytes
from app.services.receipt_assignments import (
    allocate_item_shares,
    build_assignment_rows,
    load_member_ids,
    validate_payer,
    validate_receipt_assignable,
)
from app.services.receipt_images import signed_urls_for_receipt, signed_urls_for_receipts

router = APIRouter(tags=["receipts"])


def _round(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _make_receipt_out(receipt: Receipt, gcs: GCSService) -> ReceiptOut:
    urls = signed_urls_for_receipt(receipt, gcs)
    return ReceiptOut.model_validate(receipt).model_copy(update={"image_urls": urls})


def _make_receipt_outs(receipts: list[Receipt], gcs: GCSService) -> list[ReceiptOut]:
    urls_by_id = signed_urls_for_receipts(receipts, gcs)
    return [
        ReceiptOut.model_validate(receipt).model_copy(
            update={"image_urls": urls_by_id.get(receipt.id, [])}
        )
        for receipt in receipts
    ]


def _effective_amount(item_in) -> Decimal:
    """Return the line amount to use for assignments: final_line_total if provided, else amount."""
    if item_in.final_line_total is not None:
        return Decimal(str(item_in.final_line_total))
    return Decimal(str(item_in.amount))


def _positive_ocr_items(items):
    """Yield (sort_order, item, final_line_total) for OCR items with a positive final_line_total.

    Free / complimentary / zero-priced lines are excluded at the OCR prompt stage, but this
    filter enforces the same rule defensively so the DB's `amount > 0` check can never be hit.
    sort_order is re-indexed across the surviving items so the persisted sequence is contiguous.
    """
    sort_index = 0
    for item in items:
        final_total = _round(Decimal(str(item.final_line_total)))
        if final_total <= 0:
            continue
        yield sort_index, item, final_total
        sort_index += 1


async def _get_receipt_for_group(
    db: AsyncSession, group_id: uuid.UUID, receipt_id: uuid.UUID
) -> Receipt:
    receipt = await db.get(Receipt, receipt_id)
    if not receipt or receipt.group_id != group_id:
        raise HTTPException(status_code=404, detail="Receipt not found")
    return receipt


async def _apply_balance_guards(
    db: AsyncSession,
    group_id: uuid.UUID,
    before: dict,
    after: dict,
    confirm_balance_change: bool,
) -> None:
    """Former-member protection first, then the unlinked-settlement confirmation."""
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


async def _serialize_receipt_share(
    db: AsyncSession,
    receipt: Receipt,
    current_user_id: uuid.UUID,
    balances: dict | None = None,
) -> ReceiptShareOut:
    share_totals_map = await get_receipt_share_totals(db, [receipt.id])
    share_totals = share_totals_map.get(receipt.id, {})
    paid_map = await get_paid_map(db, receipt_ids=[receipt.id])
    members = (
        await db.scalars(select(GroupMember).where(GroupMember.group_id == receipt.group_id))
    ).all()
    user_ids = {m.user_id for m in members} | set(share_totals.keys())
    users = (await db.scalars(select(User).where(User.id.in_(user_ids)))).all() if user_ids else []
    display_name_map = {u.id: u.display_name for u in users}
    lines = build_receipt_share_lines(receipt, share_totals, display_name_map, paid_map)
    if balances is None:
        balances = await compute_group_balances(db, receipt.group_id)
    can_mark_paid, my_share_amount, mark_paid_amount = receipt_mark_paid_flags(
        receipt, share_totals, current_user_id, paid_map, balances
    )
    return ReceiptShareOut(
        id=receipt.id,
        group_id=receipt.group_id,
        nickname=receipt.nickname,
        merchant_name=receipt.merchant_name,
        total_amount=receipt.total_amount,
        currency=receipt.currency,
        paid_by_user_id=receipt.paid_by_user_id,
        status=receipt.status.value if hasattr(receipt.status, "value") else str(receipt.status),
        splits=[ReceiptShareLineOut(**line) for line in lines],
        can_mark_paid=can_mark_paid,
        my_share_amount=my_share_amount,
        mark_paid_amount=mark_paid_amount,
    )


@router.post("/groups/{group_id}/receipts", response_model=ReceiptOut, status_code=201)
async def upload_receipt(
    group_id: uuid.UUID,
    files: list[UploadFile] = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    gcs: GCSService = Depends(get_gcs_service),
):
    await require_group_member(group_id, user, db)
    if not files:
        raise HTTPException(status_code=400, detail="At least one file is required")

    images_base64: list[str] = []
    jpeg_bodies: list[bytes] = []

    for upload in files:
        body = await upload.read()
        if len(body) > 10 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="File too large (max 10 MB per file)")
        content_type = upload.content_type or ""
        jpeg_body = image_bytes_to_jpeg_bytes(body, content_type)
        jpeg_bodies.append(jpeg_body)
        images_base64.append(base64.b64encode(jpeg_body).decode())

    if not jpeg_bodies:
        raise HTTPException(status_code=400, detail="At least one file is required")

    receipt_id = uuid.uuid4()
    settings = get_settings()
    gcs_paths: list[str] = []
    for i, jpeg_body in enumerate(jpeg_bodies):
        gcs_path = await asyncio.to_thread(
            gcs.upload_image,
            settings.receipts_image_folder,
            f"{receipt_id}_{i}.jpg",
            jpeg_body,
            "image/jpeg",
        )
        if gcs_path is None:
            raise HTTPException(status_code=500, detail="Failed to upload receipt image")
        gcs_paths.append(gcs_path)

    receipt = Receipt(
        id=receipt_id,
        group_id=group_id,
        uploaded_by=user.id,
        image_gcs_path=gcs_paths[0],
        image_gcs_paths=gcs_paths,
        status="pending_ocr",
    )
    db.add(receipt)
    await db.flush()  # persist receipt row so LineItem FK references are valid

    try:
        extraction = await extract_receipt_items(images_base64)
        parsed = extraction.result
        receipt.merchant_name = parsed.merchant_name
        receipt.currency = parsed.currency
        if parsed.total_amount is not None:
            receipt.total_amount = _round(Decimal(str(parsed.total_amount)))
        receipt.ocr_raw_response = {
            "parsed": parsed.model_dump(mode="json"),
            "retried": extraction.retried,
            "sum_gap": str(extraction.sum_gap),
            "unallocated": list(extraction.unallocated),
        }
        receipt.status = "pending_review"
        for sort_index, item, final_total in _positive_ocr_items(parsed.items):
            # OCR may return sub-cent amounts; normalise to cents (ROUND_HALF_UP)
            # before persisting so amount and final_line_total always agree.
            db.add(
                LineItem(
                    receipt_id=receipt.id,
                    group_id=group_id,
                    description=item.description,
                    amount=final_total,
                    uncertain=item.confidence < 0.85,
                    sort_order=sort_index,
                    quantity=item.quantity,
                    price_per_unit=_round(Decimal(str(item.price_per_unit))),
                    line_subtotal=_round(Decimal(str(item.line_subtotal))),
                    line_discount=_round(Decimal(str(item.line_discount))),
                    final_line_total=final_total,
                    confidence=item.confidence,
                )
            )
    except Exception as exc:  # noqa: BLE001
        receipt.status = "ocr_failed"
        receipt.ocr_error = str(exc)
    await db.commit()
    await db.refresh(receipt)
    return await asyncio.to_thread(_make_receipt_out, receipt, gcs)


@router.get("/receipts/{receipt_id}", response_model=ReceiptOut)
async def get_receipt(
    receipt_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    gcs: GCSService = Depends(get_gcs_service),
):
    receipt = await db.get(Receipt, receipt_id)
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    await require_group_member(receipt.group_id, user, db)
    return await asyncio.to_thread(_make_receipt_out, receipt, gcs)


@router.patch("/receipts/{receipt_id}", response_model=ReceiptOut)
async def patch_receipt(
    receipt_id: uuid.UUID,
    payload: ReceiptPatchRequest,
    confirm_balance_change: bool = False,
    confirm_currency_conversion: bool = False,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    gcs: GCSService = Depends(get_gcs_service),
):
    receipt = await db.get(Receipt, receipt_id)
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    await require_group_member(receipt.group_id, user, db)
    await lock_group(db, receipt.group_id)
    before = await compute_group_balances(db, receipt.group_id)

    if payload.nickname is not None:
        receipt.nickname = payload.nickname or None
    if payload.merchant_name is not None:
        receipt.merchant_name = payload.merchant_name or None
    if payload.total_amount is not None:
        receipt.total_amount = payload.total_amount
    if payload.currency is not None:
        stripped = payload.currency.strip()
        if stripped:
            try:
                new_currency = normalize_currency_strict(stripped)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        else:
            new_currency = None
        old_currency = receipt.currency
        if new_currency != old_currency:
            if (
                receipt.status == "assigned"
                and is_zar_code(old_currency)
                and not is_zar_code(new_currency)
                and await receipt_has_linked_settlements(db, receipt.id)
            ):
                raise HTTPException(
                    status_code=409,
                    detail="Cannot change the currency after someone marked this receipt as paid",
                )
            if not is_zar_code(old_currency) and is_zar_code(new_currency):
                # Converting a foreign receipt to rand must be an explicit
                # confirmation that the amounts were actually converted.
                if not confirm_currency_conversion:
                    raise HTTPException(
                        status_code=409,
                        detail={
                            "code": "currency_conversion_required",
                            "message": (
                                "Changing this receipt to ZAR counts its amounts as rand. "
                                "Confirm that you have converted the total and line items "
                                "to rand first."
                            ),
                        },
                    )
            receipt.currency = new_currency

    await db.flush()
    after = await compute_group_balances(db, receipt.group_id)
    await _apply_balance_guards(db, receipt.group_id, before, after, confirm_balance_change)

    await db.commit()
    await db.refresh(receipt)
    return await asyncio.to_thread(_make_receipt_out, receipt, gcs)


@router.get("/receipts/{receipt_id}/items", response_model=list[OCRLineItemOut])
async def get_receipt_items(
    receipt_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    receipt = await db.get(Receipt, receipt_id)
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    await require_group_member(receipt.group_id, user, db)
    rows = (
        await db.scalars(
            select(LineItem)
            .where(LineItem.receipt_id == receipt_id)
            .order_by(LineItem.sort_order)
        )
    ).all()

    item_ids = [row.id for row in rows]
    assignments_by_item: dict[uuid.UUID, list[ItemAssignment]] = {}
    if item_ids:
        assignments = (
            await db.scalars(
                select(ItemAssignment).where(ItemAssignment.line_item_id.in_(item_ids))
            )
        ).all()
        for assignment in assignments:
            assignments_by_item.setdefault(assignment.line_item_id, []).append(assignment)

    out = []
    for row in rows:
        item_out = OCRLineItemOut.model_validate(row)
        item_assignments = sorted(
            assignments_by_item.get(row.id, []), key=lambda a: str(a.user_id)
        )
        item_out.assignments = [
            ReceiptItemAssignmentOut(
                user_id=a.user_id,
                share_type=(
                    a.share_type.value if hasattr(a.share_type, "value") else str(a.share_type)
                ),
                share_amount=Decimal(str(a.share_amount)),
            )
            for a in item_assignments
        ]
        if len(item_assignments) == 1 and _share_type(item_assignments[0]) == ShareType.full:
            item_out.assignee = str(item_assignments[0].user_id)
        else:
            item_out.assignee = None
        out.append(item_out)
    return out


def _share_type(assignment: ItemAssignment) -> ShareType:
    if isinstance(assignment.share_type, ShareType):
        return assignment.share_type
    return ShareType(assignment.share_type)


@router.put("/receipts/{receipt_id}/items", response_model=ReceiptOut)
async def update_receipt_items(
    receipt_id: uuid.UUID,
    payload: ReceiptUpdateItemsRequest,
    confirm_balance_change: bool = False,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    gcs: GCSService = Depends(get_gcs_service),
):
    receipt = await db.get(Receipt, receipt_id)
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    await require_group_member(receipt.group_id, user, db)
    if receipt.status not in ("pending_review", "confirmed", "assigned"):
        raise HTTPException(status_code=400, detail="Receipt not editable in current state")
    if not payload.items:
        raise HTTPException(status_code=400, detail="At least one line item is required")
    if await receipt_has_linked_settlements(db, receipt.id):
        raise HTTPException(
            status_code=409,
            detail="Cannot change items after someone marked this receipt as paid",
        )

    any_shares = any(item.shares is not None for item in payload.items)
    all_shares = all(item.shares is not None for item in payload.items)
    if any_shares != all_shares:
        raise HTTPException(status_code=400, detail="Assignments must be provided for all items or none")
    atomic = any_shares
    if atomic and payload.paid_by is None:
        raise HTTPException(status_code=400, detail="paid_by is required when shares are provided")
    if not atomic and payload.paid_by is not None:
        raise HTTPException(
            status_code=400,
            detail="paid_by can only be provided together with shares on every item",
        )
    if not atomic and payload.currency is not None:
        raise HTTPException(
            status_code=400,
            detail="currency can only be converted together with assignments (shares on every item)",
        )
    for item in payload.items:
        if _effective_amount(item) <= 0:
            raise HTTPException(
                status_code=400,
                detail=f"Item '{item.description}' must have a positive amount",
            )

    # An atomic save may convert the currency in the same transaction so no
    # state exists where stored foreign amounts count as rand.
    pending_currency: str | None = None
    if atomic and payload.currency is not None:
        stripped = payload.currency.strip()
        if stripped:
            try:
                new_currency = normalize_currency_strict(stripped)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        else:
            new_currency = None
        if new_currency != receipt.currency:
            if (
                not is_zar_code(receipt.currency)
                and is_zar_code(new_currency)
                and not payload.confirm_currency_conversion
            ):
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "currency_conversion_required",
                        "message": (
                            "Changing this receipt to ZAR counts its amounts as rand. "
                            "Confirm that you have converted the total and line items "
                            "to rand first."
                        ),
                    },
                )
            pending_currency = new_currency

    await lock_group(db, receipt.group_id)
    before = await compute_group_balances(db, receipt.group_id)
    member_ids = await load_member_ids(db, receipt.group_id)
    # Re-check under the lock: a concurrent mark-as-paid may have committed
    # between the first check and the lock.
    if await receipt_has_linked_settlements(db, receipt.id):
        raise HTTPException(
            status_code=409,
            detail="Cannot change items after someone marked this receipt as paid",
        )

    planned: list[list[tuple[uuid.UUID, str, Decimal]]] = []
    if atomic:
        if pending_currency is not None:
            # Apply the conversion before validation so the ZAR check sees the
            # currency this transaction is saving.
            receipt.currency = pending_currency
        validate_receipt_assignable(receipt.currency)
        validate_payer(payload.paid_by, member_ids)
        for item in payload.items:
            planned.append(
                allocate_item_shares(
                    _effective_amount(item), item.shares, member_ids, item.description
                )
            )

    await db.execute(delete(LineItem).where(LineItem.receipt_id == receipt.id))
    await db.flush()
    new_items: list[LineItem] = []
    for index, item in enumerate(payload.items):
        effective = _effective_amount(item)
        line_item = LineItem(
            receipt_id=receipt.id,
            group_id=receipt.group_id,
            description=item.description,
            amount=effective,
            uncertain=False,
            sort_order=index,
            quantity=item.quantity,
            price_per_unit=item.price_per_unit,
            line_subtotal=item.line_subtotal,
            line_discount=item.line_discount,
            final_line_total=item.final_line_total if item.final_line_total is not None else effective,
        )
        db.add(line_item)
        new_items.append(line_item)
    await db.flush()

    if atomic:
        for line_item, allocated in zip(new_items, planned, strict=True):
            for row in build_assignment_rows(line_item.id, allocated):
                db.add(row)
        receipt.status = "assigned"
        receipt.paid_by_user_id = payload.paid_by
    elif receipt.status == "assigned":
        # Plain replacement without assignments: the receipt is excluded from
        # balances until it is assigned again.
        receipt.status = "confirmed"
        receipt.paid_by_user_id = None
    receipt.version += 1

    await db.flush()
    after = await compute_group_balances(db, receipt.group_id)
    await _apply_balance_guards(db, receipt.group_id, before, after, confirm_balance_change)

    await db.commit()
    await db.refresh(receipt)
    return await asyncio.to_thread(_make_receipt_out, receipt, gcs)


@router.post("/receipts/{receipt_id}/assign", response_model=ReceiptOut)
async def assign_receipt(
    receipt_id: uuid.UUID,
    payload: ReceiptAssignRequest,
    confirm_balance_change: bool = False,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    gcs: GCSService = Depends(get_gcs_service),
):
    receipt = await db.get(Receipt, receipt_id)
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    await require_group_member(receipt.group_id, user, db)
    if receipt.status not in ("confirmed", "assigned"):
        raise HTTPException(status_code=400, detail="Receipt must be confirmed before assignment")
    if await receipt_has_linked_settlements(db, receipt.id):
        raise HTTPException(
            status_code=409,
            detail="Cannot reassign after someone marked this receipt as paid",
        )

    await lock_group(db, receipt.group_id)
    before = await compute_group_balances(db, receipt.group_id)
    member_ids = await load_member_ids(db, receipt.group_id)
    # Re-check under the lock: a concurrent mark-as-paid may have committed
    # between the first check and the lock.
    if await receipt_has_linked_settlements(db, receipt.id):
        raise HTTPException(
            status_code=409,
            detail="Cannot reassign after someone marked this receipt as paid",
        )
    validate_receipt_assignable(receipt.currency)
    validate_payer(payload.paid_by, member_ids)

    line_items = (
        await db.scalars(
            select(LineItem).where(LineItem.receipt_id == receipt.id).order_by(LineItem.sort_order)
        )
    ).all()
    item_by_id = {line_item.id: line_item for line_item in line_items}
    if {assignment.line_item_id for assignment in payload.assignments} != set(item_by_id) or len(
        payload.assignments
    ) != len(item_by_id):
        raise HTTPException(
            status_code=400, detail="Assignments must include all line items exactly once"
        )

    # Allocate every item's shares before deleting the previous assignments so a
    # failed reassignment leaves the existing rows untouched.
    plan: list[tuple[uuid.UUID, list[tuple[uuid.UUID, str, Decimal]]]] = []
    seen_items: set[uuid.UUID] = set()
    for assignment in payload.assignments:
        if assignment.line_item_id in seen_items:
            raise HTTPException(
                status_code=400, detail="Assignments must include all line items exactly once"
            )
        seen_items.add(assignment.line_item_id)
        item = item_by_id[assignment.line_item_id]
        allocated = allocate_item_shares(item.amount, assignment.shares, member_ids, item.description)
        plan.append((item.id, allocated))

    await db.execute(
        delete(ItemAssignment).where(
            ItemAssignment.line_item_id.in_([item.id for item in line_items])
        )
    )
    for item_id, allocated in plan:
        for row in build_assignment_rows(item_id, allocated):
            db.add(row)
    receipt.status = "assigned"
    receipt.paid_by_user_id = payload.paid_by
    receipt.version += 1

    await db.flush()
    after = await compute_group_balances(db, receipt.group_id)
    await _apply_balance_guards(db, receipt.group_id, before, after, confirm_balance_change)

    await db.commit()
    await db.refresh(receipt)
    return await asyncio.to_thread(_make_receipt_out, receipt, gcs)


@router.delete("/receipts/{receipt_id}", status_code=204)
async def delete_receipt(
    receipt_id: uuid.UUID,
    confirm_balance_change: bool = False,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    gcs: GCSService = Depends(get_gcs_service),
):
    receipt = await db.get(Receipt, receipt_id)
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    await require_group_member(receipt.group_id, user, db)
    await lock_group(db, receipt.group_id)
    before = await compute_group_balances(db, receipt.group_id)
    after = await compute_group_balances(db, receipt.group_id, exclude_receipt_ids={receipt.id})
    # Both checks run before any image is removed from storage.
    await _apply_balance_guards(db, receipt.group_id, before, after, confirm_balance_change)

    paths = effective_receipt_image_paths(receipt)
    await db.delete(receipt)
    await db.commit()
    for path in paths:
        await asyncio.to_thread(gcs.delete_image, path)


@router.get("/receipts/{receipt_id}/image")
async def receipt_image(
    receipt_id: uuid.UUID,
    index: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    gcs: GCSService = Depends(get_gcs_service),
):
    receipt = await db.get(Receipt, receipt_id)
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    await require_group_member(receipt.group_id, user, db)

    paths = effective_receipt_image_paths(receipt)
    if not paths or index >= len(paths):
        raise HTTPException(status_code=404, detail="Receipt image not found")
    image_bytes = await asyncio.to_thread(gcs.download_image, paths[index])
    if image_bytes is None:
        raise HTTPException(status_code=404, detail="Receipt image not found")
    return Response(
        content=image_bytes,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.get("/groups/{group_id}/receipts", response_model=list[ReceiptOut])
async def list_group_receipts(
    group_id: uuid.UUID,
    status: str | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    gcs: GCSService = Depends(get_gcs_service),
):
    await require_group_member(group_id, user, db)
    query = select(Receipt).where(Receipt.group_id == group_id).order_by(Receipt.created_at.desc())
    if status:
        query = query.where(Receipt.status == status)
    rows = (await db.scalars(query)).all()
    return await asyncio.to_thread(_make_receipt_outs, list(rows), gcs)


@router.post("/groups/{group_id}/receipts/{receipt_id}/mark-paid", response_model=ReceiptShareOut)
async def mark_receipt_paid(
    group_id: uuid.UUID,
    receipt_id: uuid.UUID,
    payload: MarkPaidRequest | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await require_group_member(group_id, user, db)
    receipt = await _get_receipt_for_group(db, group_id, receipt_id)
    await lock_group(db, group_id)
    balances = await compute_group_balances(db, group_id)
    expected = payload.expected_amount if payload else None
    await create_receipt_mark_paid(db, group_id, receipt, user.id, balances, expected)
    balances = await compute_group_balances(db, group_id)
    return await _serialize_receipt_share(db, receipt, user.id, balances)


@router.delete("/groups/{group_id}/receipts/{receipt_id}/mark-paid", response_model=ReceiptShareOut)
async def unmark_receipt_paid(
    group_id: uuid.UUID,
    receipt_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await require_group_member(group_id, user, db)
    receipt = await _get_receipt_for_group(db, group_id, receipt_id)
    await lock_group(db, group_id)
    before = await compute_group_balances(db, group_id)
    await delete_receipt_mark_paid(db, group_id, receipt, user.id)
    await db.flush()
    after = await compute_group_balances(db, group_id)
    await _apply_balance_guards(db, group_id, before, after, confirm_balance_change=True)
    await db.commit()
    balances = await compute_group_balances(db, group_id)
    return await _serialize_receipt_share(db, receipt, user.id, balances)
