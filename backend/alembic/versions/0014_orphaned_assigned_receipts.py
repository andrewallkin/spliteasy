"""reset receipts marked assigned but missing item assignments

Item replacement used to cascade-delete item_assignments while leaving the
receipt in the assigned state, so it contributed nothing to balances. Such
receipts are moved back to confirmed so users can find and reassign them.

Revision ID: 0014_orphaned_assigned_receipts
Revises: 0013_split_types_and_weights
Create Date: 2027-01-01
"""

from alembic import op
import sqlalchemy as sa

revision = "0014_orphaned_assigned_receipts"
down_revision = "0013_split_types_and_weights"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE receipts
            SET status = 'confirmed'
            WHERE status = 'assigned'
              AND EXISTS (
                  SELECT 1
                  FROM line_items li
                  WHERE li.receipt_id = receipts.id
                    AND NOT EXISTS (
                        SELECT 1
                        FROM item_assignments ia
                        WHERE ia.line_item_id = li.id
                    )
              )
            """
        )
    )


def downgrade() -> None:
    # Data migration: nothing to restore; receipts stay in the confirmed state.
    pass
