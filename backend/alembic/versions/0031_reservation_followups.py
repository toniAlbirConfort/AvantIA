"""Follow-up status of Avantio information requests, read from their detail pages.

Revision ID: 0031
Revises: 0030
"""

import sqlalchemy as sa

from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0001 builds fresh databases from the current models, which already include it.
    if not sa.inspect(op.get_bind()).has_table("reservation_followups"):
        op.create_table(
            "reservation_followups",
            sa.Column("locator", sa.String(length=150), nullable=False),
            sa.Column("status", sa.String(length=120), nullable=True),
            sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("changed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("failures", sa.Integer(), nullable=False),
            sa.Column("last_error", sa.String(length=200), nullable=True),
            sa.PrimaryKeyConstraint("locator"),
        )


def downgrade() -> None:
    op.drop_table("reservation_followups")
