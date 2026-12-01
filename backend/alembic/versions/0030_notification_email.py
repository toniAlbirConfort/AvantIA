"""Email escalation of long-standing critical notices.

Revision ID: 0030
Revises: 0029
"""

import sqlalchemy as sa

from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0001 builds fresh databases from the current models, which already include it.
    existing = {item["name"] for item in sa.inspect(op.get_bind()).get_columns("notifications")}
    if "emailed_at" not in existing:
        op.add_column(
            "notifications", sa.Column("emailed_at", sa.DateTime(timezone=True), nullable=True)
        )


def downgrade() -> None:
    op.drop_column("notifications", "emailed_at")
