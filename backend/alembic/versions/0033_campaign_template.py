"""Proposed texts a campaign started from (win-back or short-break offer).

Revision ID: 0033
Revises: 0032
"""

import sqlalchemy as sa

from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0001 builds fresh databases from the current models, which already include it.
    existing = {
        item["name"] for item in sa.inspect(op.get_bind()).get_columns("mailing_campaigns")
    }
    if "template" not in existing:
        op.add_column(
            "mailing_campaigns",
            sa.Column("template", sa.String(30), nullable=False, server_default="recovery"),
        )


def downgrade() -> None:
    op.drop_column("mailing_campaigns", "template")
