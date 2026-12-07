"""Campaign events reported by Brevo (delivered, opened, clicked, bounced, spam...).

Revision ID: 0034
Revises: 0033
"""

import sqlalchemy as sa

from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0001 builds fresh databases from the current models, which already include it.
    if sa.inspect(op.get_bind()).has_table("mailing_events"):
        return
    op.create_table(
        "mailing_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("dedupe_key", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "campaign_id", sa.Integer(),
            sa.ForeignKey("mailing_campaigns.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column(
            "recipient_id", sa.Integer(),
            sa.ForeignKey("mailing_recipients.id", ondelete="SET NULL"), nullable=True,
        ),
        sa.Column("brevo_campaign_id", sa.Integer(), nullable=True),
        sa.Column("email", sa.String(200), nullable=False),
        sa.Column("event", sa.String(30), nullable=False),
        sa.Column("url", sa.String(500), nullable=True),
        sa.Column("reason", sa.String(300), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_mailing_events_campaign_id", "mailing_events", ["campaign_id"])
    op.create_index("ix_mailing_events_recipient_id", "mailing_events", ["recipient_id"])


def downgrade() -> None:
    op.drop_table("mailing_events")
