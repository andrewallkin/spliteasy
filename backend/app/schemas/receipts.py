import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from app.schemas.money import Money


class ReceiptLineItemIn(BaseModel):
    description: str
    amount: Money  # kept for backwards compat; treated as final_line_total when final_line_total absent
    quantity: int = 1
    price_per_unit: Money | None = None
    line_subtotal: Money | None = None
    line_discount: Money = Decimal("0")
    final_line_total: Money | None = None
    shares: list["ShareAssignment"] | None = None


class ReceiptUpdateItemsRequest(BaseModel):
    """Replace a receipt's line items.

    Either no item carries ``shares`` (plain replacement) or every item carries
    ``shares`` and ``paid_by`` is set (atomic save: items plus assignments are
    written in one transaction and the receipt stays assigned).

    The atomic save may also carry ``currency`` with
    ``confirm_currency_conversion`` so converting a foreign receipt to rand and
    assigning it happens in one transaction — no state exists where the stored
    foreign amounts count as rand.
    """

    items: list[ReceiptLineItemIn]
    paid_by: uuid.UUID | None = None
    currency: str | None = None
    confirm_currency_conversion: bool = False


class ShareAssignment(BaseModel):
    user_id: uuid.UUID
    share_type: str


class LineItemAssignmentIn(BaseModel):
    line_item_id: uuid.UUID
    shares: list[ShareAssignment]


class ReceiptAssignRequest(BaseModel):
    paid_by: uuid.UUID
    assignments: list[LineItemAssignmentIn]


class ReceiptOut(BaseModel):
    id: uuid.UUID
    group_id: uuid.UUID
    uploaded_by: uuid.UUID
    nickname: str | None = None
    merchant_name: str | None = None
    total_amount: Decimal | None = None
    currency: str | None = None
    paid_by_user_id: uuid.UUID | None = None
    status: str
    created_at: datetime
    image_count: int = 0
    image_urls: list[str] = Field(default_factory=list)

    class Config:
        from_attributes = True


class ReceiptItemAssignmentOut(BaseModel):
    user_id: uuid.UUID
    share_type: str
    share_amount: Decimal


class OCRLineItemOut(BaseModel):
    id: uuid.UUID
    description: str
    amount: Decimal = Field(..., decimal_places=2)
    uncertain: bool
    quantity: int = 1
    price_per_unit: Decimal | None = None
    line_subtotal: Decimal | None = None
    line_discount: Decimal = Decimal("0")
    final_line_total: Decimal | None = None
    confidence: float = 0.0
    assignee: str | None = None  # user_id if 'full' assignment, None if split
    assignments: list[ReceiptItemAssignmentOut] = Field(default_factory=list)

    class Config:
        from_attributes = True


class ReceiptWithItemsOut(ReceiptOut):
    items: list[OCRLineItemOut] = Field(default_factory=list)


class ReceiptPatchRequest(BaseModel):
    nickname: str | None = None
    merchant_name: str | None = None
    total_amount: Money | None = None
    currency: str | None = None


class ReceiptShareLineOut(BaseModel):
    user_id: uuid.UUID
    display_name: str
    amount: Decimal
    is_paid: bool | None = None
    paid_at: datetime | None = None


class ReceiptShareOut(BaseModel):
    id: uuid.UUID
    group_id: uuid.UUID
    nickname: str | None = None
    merchant_name: str | None = None
    total_amount: Decimal | None = None
    currency: str | None = None
    paid_by_user_id: uuid.UUID | None = None
    status: str
    splits: list[ReceiptShareLineOut]
    can_mark_paid: bool = False
    my_share_amount: Decimal | None = None
    mark_paid_amount: Decimal | None = None
