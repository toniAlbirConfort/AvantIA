"""Campaigns sent from AvantIA through Brevo: delivery state of campaigns and recipients.

Revision ID: 0035
Revises: 0034
"""

import sqlalchemy as sa

from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None

COLUMNS = {
    "mailing_campaigns": [
        sa.Column("send_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("send_started_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("send_error", sa.String(300), nullable=True),
    ],
    "mailing_recipients": [
        sa.Column("send_status", sa.String(20), nullable=True),
        sa.Column("message_id", sa.String(200), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("send_error", sa.String(300), nullable=True),
    ],
    "mailing_events": [
        sa.Column("message_id", sa.String(200), nullable=True),
        sa.Column("test", sa.Boolean(), nullable=False, server_default="false"),
    ],
}
INDEXES = [
    ("ix_mailing_recipients_send_status", "mailing_recipients", "send_status"),
    ("ix_mailing_recipients_message_id", "mailing_recipients", "message_id"),
]


def upgrade() -> None:
    # 0001 builds fresh databases from the current models, which already include them.
    inspector = sa.inspect(op.get_bind())
    for table, columns in COLUMNS.items():
        existing = {column["name"] for column in inspector.get_columns(table)}
        for column in columns:
            if column.name not in existing:
                op.add_column(table, column)
    for name, table, column in INDEXES:
        if name not in {index["name"] for index in inspector.get_indexes(table)}:
            op.create_index(name, table, [column])


def downgrade() -> None:
    for name, table, _ in INDEXES:
        op.drop_index(name, table_name=table)
    for table, columns in COLUMNS.items():
        for column in columns:
            op.drop_column(table, column.name)
