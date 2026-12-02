"""Free date windows offered by a win-back campaign.

Revision ID: 0032
Revises: 0031
"""

import sqlalchemy as sa

from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0001 builds fresh databases from the current models, which already include it.
    existing = {
        item["name"] for item in sa.inspect(op.get_bind()).get_columns("mailing_campaigns")
    }
    if "windows" not in existing:
        op.add_column(
            "mailing_campaigns",
            sa.Column("windows", sa.JSON(), nullable=False, server_default="[]"),
        )


def downgrade() -> None:
    op.drop_column("mailing_campaigns", "windows")
