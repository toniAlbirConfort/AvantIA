"""Messages remember the header that marks them as machine-sent.

Revision ID: 0037
Revises: 0036
"""

import sqlalchemy as sa

from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0001 builds fresh databases from the current models, which already include it.
    existing = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("messages")}
    if "automated_hint" not in existing:
        op.add_column("messages", sa.Column("automated_hint", sa.String(80), nullable=True))


def downgrade() -> None:
    op.drop_column("messages", "automated_hint")
