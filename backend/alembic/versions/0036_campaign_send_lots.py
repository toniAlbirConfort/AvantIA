"""Campaign lots: part of the audience sent at a set day and time.

Revision ID: 0036
Revises: 0035
"""

import sqlalchemy as sa

from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None

CAMPAIGN_COLUMNS = [
    sa.Column("send_lot_id", sa.Integer(), nullable=True),
    sa.Column("send_limit", sa.Integer(), nullable=True),
]


def upgrade() -> None:
    # 0001 builds fresh databases from the current models, which already include them.
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("mailing_send_lots"):
        op.create_table(
            "mailing_send_lots",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "campaign_id", sa.Integer(),
                sa.ForeignKey("mailing_campaigns.id", ondelete="CASCADE"), nullable=False,
            ),
            sa.Column("size", sa.Integer(), nullable=False),
            sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("error", sa.String(300), nullable=True),
        )
        op.create_index("ix_mailing_send_lots_campaign_id", "mailing_send_lots", ["campaign_id"])
    existing = {column["name"] for column in inspector.get_columns("mailing_campaigns")}
    for column in CAMPAIGN_COLUMNS:
        if column.name not in existing:
            op.add_column("mailing_campaigns", column)
    existing = {column["name"] for column in inspector.get_columns("mailing_recipients")}
    if "lot_id" not in existing:
        op.add_column("mailing_recipients", sa.Column(
            "lot_id", sa.Integer(),
            sa.ForeignKey("mailing_send_lots.id", ondelete="SET NULL"), nullable=True,
        ))
        op.create_index("ix_mailing_recipients_lot_id", "mailing_recipients", ["lot_id"])


def downgrade() -> None:
    op.drop_index("ix_mailing_recipients_lot_id", table_name="mailing_recipients")
    op.drop_column("mailing_recipients", "lot_id")
    for column in CAMPAIGN_COLUMNS:
        op.drop_column("mailing_campaigns", column.name)
    op.drop_index("ix_mailing_send_lots_campaign_id", table_name="mailing_send_lots")
    op.drop_table("mailing_send_lots")
