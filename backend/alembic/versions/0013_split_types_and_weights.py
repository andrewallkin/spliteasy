"""add exact and shares split types plus split weights

Revision ID: 0013_split_types_weights
Revises: 0012_settlement_expense_link
Create Date: 2027-01-01
"""

import sqlalchemy as sa
from alembic import op

revision = "0013_split_types_and_weights"
down_revision = "0012_settlement_expense_link"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # PostgreSQL 12+ allows ADD VALUE inside a transaction as long as the new
    # values are not used by rows created in the same transaction.
    op.execute("ALTER TYPE split_type_enum ADD VALUE IF NOT EXISTS 'exact'")
    op.execute("ALTER TYPE split_type_enum ADD VALUE IF NOT EXISTS 'shares'")
    op.add_column(
        "manual_entry_splits",
        sa.Column("weight", sa.Numeric(7, 2), nullable=True),
    )
    op.create_check_constraint(
        "ck_manual_entry_splits_weight_positive",
        "manual_entry_splits",
        "weight IS NULL OR weight > 0",
    )


def downgrade() -> None:
    bind = op.get_bind()
    rows_using_new_types = bind.execute(
        sa.text(
            "SELECT count(*) FROM manual_entries "
            "WHERE split_type IN ('exact', 'shares')"
        )
    ).scalar_one()
    if rows_using_new_types:
        raise RuntimeError(
            "Cannot downgrade 0013: manual entries use the 'exact' or 'shares' "
            "split types. Convert or delete them first."
        )
    op.drop_constraint(
        "ck_manual_entry_splits_weight_positive", "manual_entry_splits", type_="check"
    )
    op.drop_column("manual_entry_splits", "weight")
