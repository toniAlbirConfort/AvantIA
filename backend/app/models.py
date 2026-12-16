from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def now() -> datetime:
    return datetime.now(UTC)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(100), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="operator")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (UniqueConstraint("channel", "external_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    channel: Mapped[str] = mapped_column(String(20), index=True)
    external_key: Mapped[str] = mapped_column(String(255))
    customer_name: Mapped[str | None] = mapped_column(String(255))
    customer_address: Mapped[str | None] = mapped_column(String(255))
    subject: Mapped[str | None] = mapped_column(String(500))
    kind: Mapped[str] = mapped_column(String(30), default="inquiry")
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True)
    priority: Mapped[str] = mapped_column(String(20), default="normal")
    assigned_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    active_classification: Mapped[str | None] = mapped_column(String(24), index=True)
    # Stored as an identifier without a foreign key because Message already points back
    # to Conversation; a second FK would make SQLAlchemy's messages relationship ambiguous.
    active_classification_message_id: Mapped[int | None] = mapped_column(Integer)
    classification_open: Mapped[bool] = mapped_column(Boolean, default=False)
    classification_resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    classification_resolved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    analysis: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    last_inbound_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    overdue_alerted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    messages: Mapped[list[Message]] = relationship(
        back_populates="conversation", order_by="Message.id"
    )
    drafts: Mapped[list[Draft]] = relationship(back_populates="conversation", order_by="Draft.id")


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("channel", "provider_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    provider_id: Mapped[str] = mapped_column(String(500))
    direction: Mapped[str] = mapped_column(String(10))
    body: Mapped[str] = mapped_column(Text)
    html_body: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(String(500))
    sender: Mapped[str | None] = mapped_column(String(255))
    recipient: Mapped[str | None] = mapped_column(String(255))
    reply_to_id: Mapped[str | None] = mapped_column(String(500))
    references: Mapped[str | None] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(Text)
    classification_label: Mapped[str | None] = mapped_column(String(24), index=True)
    classification_confidence: Mapped[str | None] = mapped_column(String(12))
    classification_reason: Mapped[str | None] = mapped_column(String(300))
    classification_data: Mapped[dict | None] = mapped_column(JSON)
    classification_override: Mapped[str | None] = mapped_column(String(24))
    classification_model: Mapped[str | None] = mapped_column(String(100))
    classification_reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    classification_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the sender wrote it (email Date header); created_at is when AvantIA ingested it.
    email_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Header that marks a machine-sent email (List-Unsubscribe, Feedback-ID...), if any.
    automated_hint: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class AppSetting(Base):
    """Switches changed from the app at runtime, which take precedence over .env."""

    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class RegistrationCheck(Base):
    """Whether an email consultation ended up registered in Avantio (one row per conversation).

    status: pending (waiting for its deadline), registered (a matching Avantio reservation
    exists), excluded (not a new consultation: existing guest, vendor, follow-up...), alerted
    (deadline passed with no reservation). ``reason`` explains excluded/registered outcomes.
    """

    __tablename__ = "registration_checks"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), unique=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"))
    customer_email: Mapped[str | None] = mapped_column(String(255), index=True)
    customer_name: Mapped[str | None] = mapped_column(String(255))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    reason: Mapped[str | None] = mapped_column(String(60))
    locator: Mapped[str | None] = mapped_column(String(150))
    mode: Mapped[str | None] = mapped_column(String(12))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    alerted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set when an operator links a reservation by hand or marks the alert as not applicable.
    resolved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # Second check from the mailbox's Sent folder (app.registration_replies): the team's last
    # email to the customer after the consultation. The body is never stored.
    staff_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    staff_reply_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    staff_reply_subject: Mapped[str | None] = mapped_column(String(500))
    staff_reply_sender: Mapped[str | None] = mapped_column(String(255))
    staff_reply_in_thread: Mapped[bool | None] = mapped_column(Boolean)
    # What the model reads in that reply (app.registration_replies.SUGGESTIONS). Only a hint
    # for the operator: it never resolves the check by itself.
    suggestion: Mapped[str | None] = mapped_column(String(30))
    suggestion_reason: Mapped[str | None] = mapped_column(String(300))
    suggestion_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AutoReply(Base):
    """Out-of-hours acknowledgement decided for one inbound message (shadow, sent or failed)."""

    __tablename__ = "auto_replies"
    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), unique=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    recipient: Mapped[str] = mapped_column(String(255), index=True)
    mode: Mapped[str] = mapped_column(String(12), index=True)
    language: Mapped[str] = mapped_column(String(8))
    subject: Mapped[str] = mapped_column(String(500))
    text: Mapped[str] = mapped_column(Text)
    provider_id: Mapped[str | None] = mapped_column(String(500))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # Last email the team sent to the recipient, from the mailbox's Sent folder
    # (app.staff_replies). staff_checked_at stays empty until the folder is looked up.
    staff_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    staff_last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    staff_last_subject: Mapped[str | None] = mapped_column(String(500))
    staff_last_in_thread: Mapped[bool | None] = mapped_column(Boolean)


class MessageAnnotation(Base):
    """Human ground truth for one inbound message, used to evaluate and guide the model."""

    __tablename__ = "message_annotations"
    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), unique=True)
    intent: Mapped[str] = mapped_column(String(40), index=True)
    label: Mapped[str] = mapped_column(String(24))
    expected: Mapped[dict | None] = mapped_column(JSON)
    note: Mapped[str | None] = mapped_column(String(300))
    split: Mapped[str] = mapped_column(String(12), index=True)
    predicted_label: Mapped[str | None] = mapped_column(String(24))
    predicted_confidence: Mapped[str | None] = mapped_column(String(12))
    predicted_data: Mapped[dict | None] = mapped_column(JSON)
    predicted_model: Mapped[str | None] = mapped_column(String(100))
    annotated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Draft(Base):
    __tablename__ = "drafts"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    source_message_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id"), unique=True)
    text: Mapped[str] = mapped_column(Text)
    # Rich-text body, subject and CC chosen in the reply composer (email only).
    html_body: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(String(500))
    cc: Mapped[str | None] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(30), default="pending")
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider_id: Mapped[str | None] = mapped_column(String(500))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    conversation: Mapped[Conversation] = relationship(back_populates="drafts")


class EmailSignature(Base):
    """Signature of one operator for one sending mailbox ("*" applies to every mailbox)."""

    __tablename__ = "email_signatures"
    __table_args__ = (UniqueConstraint("user_id", "mailbox"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    mailbox: Mapped[str] = mapped_column(String(255))
    html_body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class BookingTask(Base):
    __tablename__ = "booking_tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), unique=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"))
    extracted: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(30), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ImportBatch(Base):
    __tablename__ = "import_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset: Mapped[str] = mapped_column(String(20), default="availability", index=True)
    source: Mapped[str] = mapped_column(String(30))
    filename: Mapped[str] = mapped_column(String(255))
    checksum: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20))
    error: Mapped[str | None] = mapped_column(Text)
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    parser_version: Mapped[str | None] = mapped_column(String(20))
    warnings: Mapped[list | None] = mapped_column(JSON, default=list)
    changes: Mapped[list | None] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PropertySnapshot(Base):
    __tablename__ = "property_snapshots"
    __table_args__ = (UniqueConstraint("batch_id", "property_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("import_batches.id"), index=True)
    source_row: Mapped[int] = mapped_column(Integer)
    row_hash: Mapped[str] = mapped_column(String(64))
    property_id: Mapped[str] = mapped_column(String(100), index=True)
    name: Mapped[str] = mapped_column(String(255))
    status_original: Mapped[str] = mapped_column(String(100))
    active: Mapped[bool] = mapped_column(Boolean)
    category: Mapped[str] = mapped_column(String(100))
    capacity: Mapped[int] = mapped_column(Integer)
    building: Mapped[str | None] = mapped_column(String(255))
    city: Mapped[str | None] = mapped_column(String(150))
    address: Mapped[str | None] = mapped_column(String(255))


class ReservationSnapshot(Base):
    __tablename__ = "reservation_snapshots"
    __table_args__ = (UniqueConstraint("batch_id", "locator"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("import_batches.id"), index=True)
    source_batch_id: Mapped[int | None] = mapped_column(ForeignKey("import_batches.id"))
    source_row: Mapped[int] = mapped_column(Integer)
    row_hash: Mapped[str] = mapped_column(String(64))
    locator: Mapped[str] = mapped_column(String(150), index=True)
    property_id: Mapped[str] = mapped_column(String(100), index=True)
    status_original: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(30))
    created_on: Mapped[date | None] = mapped_column(Date)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    nights: Mapped[int] = mapped_column(Integer)
    adults: Mapped[int] = mapped_column(Integer)
    children: Mapped[int] = mapped_column(Integer)
    infants: Mapped[int] = mapped_column(Integer)
    display_name: Mapped[str] = mapped_column(String(255))
    portal: Mapped[str | None] = mapped_column(String(100))
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    net: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    tax: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    paid: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    pending: Mapped[Decimal] = mapped_column(Numeric(12, 2))


class AvailabilitySlot(Base):
    __tablename__ = "availability_slots"
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("import_batches.id"), index=True)
    property_id: Mapped[str] = mapped_column(String(100), index=True)
    property_name: Mapped[str] = mapped_column(String(255))
    capacity: Mapped[int] = mapped_column(Integer)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20))


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(500), unique=True)
    kind: Mapped[str] = mapped_column(String(30))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("conversations.id"))
    action: Mapped[str] = mapped_column(String(80))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class MailCursor(Base):
    __tablename__ = "mail_cursors"
    id: Mapped[int] = mapped_column(primary_key=True)
    mailbox: Mapped[str] = mapped_column(String(255), unique=True)
    uidvalidity: Mapped[int] = mapped_column(Integer)
    last_uid: Mapped[int] = mapped_column(Integer, default=0)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)


class ReservationSyncState(Base):
    __tablename__ = "reservation_sync_states"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    status: Mapped[str] = mapped_column(String(20), default="idle")
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_batch_id: Mapped[int | None] = mapped_column(ForeignKey("import_batches.id"))
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    interval_hours: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class TariffSeason(Base):
    __tablename__ = "tariff_seasons"
    __table_args__ = (
        UniqueConstraint(
            "tariff_name", "rate_plan", "start_date", name="uq_tariff_seasons_name_plan_start"
        ),
        CheckConstraint("end_date >= start_date", name="ck_tariff_seasons_valid_range"),
        CheckConstraint("nightly_rate >= 0", name="ck_tariff_seasons_nonnegative_rate"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tariff_name: Mapped[str] = mapped_column(String(180), index=True)
    rate_plan: Mapped[str] = mapped_column(String(20))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    nightly_rate: Mapped[Decimal] = mapped_column(Numeric(10, 2))


class TariffHoliday(Base):
    __tablename__ = "tariff_holidays"
    __table_args__ = (
        CheckConstraint(
            "scope IN ('national', 'regional', 'municipal')", name="ck_tariff_holidays_scope"
        ),
        UniqueConstraint(
            "holiday_date", "name", "scope", "region", "municipality",
            name="uq_tariff_holidays_identity",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    holiday_date: Mapped[date] = mapped_column(Date, index=True)
    name: Mapped[str] = mapped_column(String(180))
    scope: Mapped[str] = mapped_column(String(20))
    region: Mapped[str | None] = mapped_column(String(150))
    municipality: Mapped[str | None] = mapped_column(String(150))
    source: Mapped[str] = mapped_column(String(255), default="manual")
    source_reference: Mapped[str | None] = mapped_column(String(120))
    source_url: Mapped[str | None] = mapped_column(String(500))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TariffStudy(Base):
    __tablename__ = "tariff_studies"
    __table_args__ = (
        CheckConstraint("period_end >= period_start", name="ck_tariff_studies_valid_range"),
        CheckConstraint("guests >= 1", name="ck_tariff_studies_valid_guests"),
        CheckConstraint("nights >= 1", name="ck_tariff_studies_valid_nights"),
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'partial', 'failed')",
            name="ck_tariff_studies_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    guests: Mapped[int] = mapped_column(Integer)
    nights: Mapped[int] = mapped_column(Integer)
    tariff_names: Mapped[list] = mapped_column(JSON, default=list)
    parameters: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    algorithm_version: Mapped[str] = mapped_column(String(20), default="1.0")
    error: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TariffMarketObservation(Base):
    """A competitor price captured by hand (for example from Booking) for one SA group."""

    __tablename__ = "tariff_market_observations"
    __table_args__ = (
        CheckConstraint("nights >= 1", name="ck_tariff_market_observations_nights"),
        CheckConstraint("guests >= 1", name="ck_tariff_market_observations_guests"),
        CheckConstraint("nightly_rate > 0", name="ck_tariff_market_observations_rate"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tariff_name: Mapped[str] = mapped_column(String(180), index=True)
    competitor: Mapped[str] = mapped_column(String(180))
    unit_label: Mapped[str | None] = mapped_column(String(120))
    stay_date: Mapped[date] = mapped_column(Date, index=True)
    nights: Mapped[int] = mapped_column(Integer)
    guests: Mapped[int] = mapped_column(Integer)
    nightly_rate: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    source: Mapped[str] = mapped_column(String(255))
    observed_on: Mapped[date] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TariffProjection(Base):
    """A yearly SA projection: next year's seasons derived from the current ones."""

    __tablename__ = "tariff_projections"
    __table_args__ = (
        CheckConstraint("target_year > base_year", name="ck_tariff_projections_years"),
        CheckConstraint("status IN ('draft', 'applied')", name="ck_tariff_projections_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    base_year: Mapped[int] = mapped_column(Integer)
    target_year: Mapped[int] = mapped_column(Integer)
    tariff_names: Mapped[list] = mapped_column(JSON, default=list)
    parameters: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    overrides: Mapped[dict] = mapped_column(JSON, default=dict)
    move_easter: Mapped[bool] = mapped_column(Boolean, default=True)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    algorithm_version: Mapped[str] = mapped_column(String(20))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    applied_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Report(Base):
    """An HTML report stored in the app, such as a market study prepared with Claude."""

    __tablename__ = "reports"
    __table_args__ = (
        CheckConstraint("source IN ('claude', 'app')", name="ck_reports_source"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(20), default="claude", index=True)
    html_body: Mapped[str] = mapped_column(Text)
    original_url: Mapped[str | None] = mapped_column(String(500))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class Customer(Base):
    """Current state of a customer from the Avantio customer export, keyed by its Avantio id."""

    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(primary_key=True)
    avantio_id: Mapped[str] = mapped_column(String(20), unique=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("import_batches.id"), index=True)
    source_row: Mapped[int] = mapped_column(Integer)
    row_hash: Mapped[str] = mapped_column(String(64))
    display_name: Mapped[str] = mapped_column(String(255))
    sort_name: Mapped[str] = mapped_column(String(255), index=True)
    search_text: Mapped[str] = mapped_column(Text)
    first_name: Mapped[str | None] = mapped_column(String(120))
    last_name: Mapped[str | None] = mapped_column(String(120))
    second_last_name: Mapped[str | None] = mapped_column(String(120))
    birth_date: Mapped[date | None] = mapped_column(Date)
    sex: Mapped[str | None] = mapped_column(String(20))
    nationality: Mapped[str | None] = mapped_column(String(80))
    street: Mapped[str | None] = mapped_column(String(200))
    street_number: Mapped[str | None] = mapped_column(String(40))
    door: Mapped[str | None] = mapped_column(String(40))
    postal_code: Mapped[str | None] = mapped_column(String(40))
    city: Mapped[str | None] = mapped_column(String(120))
    province: Mapped[str | None] = mapped_column(String(120))
    country: Mapped[str | None] = mapped_column(String(80))
    region: Mapped[str | None] = mapped_column(String(120))
    document_number: Mapped[str | None] = mapped_column(String(60))
    email: Mapped[str | None] = mapped_column(String(200))
    email_alt: Mapped[str | None] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(80))
    phone_alt1: Mapped[str | None] = mapped_column(String(80))
    phone_alt2: Mapped[str | None] = mapped_column(String(80))
    language: Mapped[str | None] = mapped_column(String(40))
    customer_class: Mapped[str | None] = mapped_column(String(40))
    customer_type: Mapped[str | None] = mapped_column(String(40))
    bank_account_masked: Mapped[str | None] = mapped_column(String(40))
    tax_code: Mapped[str | None] = mapped_column(String(60))
    accounting_account: Mapped[str | None] = mapped_column(String(60))
    notes: Mapped[str | None] = mapped_column(Text)
    registered_on: Mapped[date | None] = mapped_column(Date)
    email_opt_in: Mapped[bool | None] = mapped_column(Boolean)
    stay_period: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Notification(Base):
    """In-app notice about something that happened or needs attention (see app/notifications.py).

    status: open (visible), dismissed (hidden by a user), resolved (the cause went away).
    A row is "active" while ``resolved_at`` is null, so a dismissed condition stays quiet until
    its cause clears; ``dedupe_key`` keeps a single active row per episode.
    audience: all (every user), admin, or user (only ``user_id``).
    """

    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(60), index=True)
    severity: Mapped[str] = mapped_column(String(10))
    audience: Mapped[str] = mapped_column(String(10), default="all")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(String(500))
    link: Mapped[str | None] = mapped_column(String(300))
    dedupe_key: Mapped[str] = mapped_column(String(200), index=True)
    status: Mapped[str] = mapped_column(String(12), default="open", index=True)
    occurrences: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dismissed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    # When the episode was escalated by email (or recorded in shadow mode); once per episode.
    emailed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NotificationRead(Base):
    """When each user read a notification (absence means unread)."""

    __tablename__ = "notification_reads"
    notification_id: Mapped[int] = mapped_column(
        ForeignKey("notifications.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class NotificationMute(Base):
    """A notification kind a user silenced: it stays listed but does not count as unread."""

    __tablename__ = "notification_mutes"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(60), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ReservationIssueReview(Base):
    """Someone looked at a reservation incident (see app/reservation_issues.py).

    ``issue_key`` identifies the incident (``overlap:<locator>|<locator>``, ``amounts:<locator>``...)
    so it stays reviewed across imports while the same incident persists.
    """

    __tablename__ = "reservation_issue_reviews"
    issue_key: Mapped[str] = mapped_column(String(320), primary_key=True)
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    note: Mapped[str | None] = mapped_column(String(300))


class ReservationDetail(Base):
    """Latest extra columns of the Avantio export for each reservation (one row per locator).

    Kept apart from ReservationSnapshot so free text and contact data are stored once, not
    copied by every import. Emails are only used to match email consultations; comments are
    masked for payment data before storing. Document numbers, phones and birth dates are
    never imported.
    """

    __tablename__ = "reservation_details"
    locator: Mapped[str] = mapped_column(String(150), primary_key=True)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("import_batches.id"))
    # Avantio's own "Pendiente" (payment plan); snapshots use total - paid instead.
    export_pending: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    rent_total: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    rent_net: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    rent_tax: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    extras_total: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    extras_net: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    extras_tax: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    commission: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    invoice_number: Mapped[str | None] = mapped_column(Text)
    invoice_date: Mapped[date | None] = mapped_column(Date)
    invoice_total: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    agent_locator: Mapped[str | None] = mapped_column(String(150))
    comments: Mapped[str | None] = mapped_column(Text)
    customer_avantio_id: Mapped[str | None] = mapped_column(String(40), index=True)
    customer_email: Mapped[str | None] = mapped_column(String(255), index=True)
    occupant_email: Mapped[str | None] = mapped_column(String(255), index=True)
    handled_by: Mapped[str | None] = mapped_column(String(150))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ReservationFollowup(Base):
    """Avantio's "Estado seguimiento" of an information request (one row per locator).

    The CSV export does not carry it: the server's dedicated Chrome reads it from the
    request's detail page (app.avantio_followup_fetch) and the worker stores it here.
    ``status`` is Avantio's text as shown ("Para revisar (acción pendiente)", "Desestimado -
    sin seguimiento"...); failed reads keep the last good status and count ``failures``.
    """

    __tablename__ = "reservation_followups"
    locator: Mapped[str] = mapped_column(String(150), primary_key=True)
    status: Mapped[str | None] = mapped_column(String(120))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failures: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(200))


class MailingCampaign(Base):
    """A win-back email campaign prepared from the "Clientes a recuperar" filters.

    ``filters`` keeps the retention filters the audience was built with, ``content`` the
    message per language ({"es": {"subject", "preheader", "headline", "body", "offer",
    "cta_label"}, ...}) and ``offer`` what every language shares (code, deadline, link).
    ``windows`` lists the free dates on offer ([{"id", "start", "end", "label",
    "source"}, ...]); each guest is shown the ones that suit them best.
    """

    __tablename__ = "mailing_campaigns"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150))
    status: Mapped[str] = mapped_column(String(30), default="draft")
    # Which proposed texts the campaign started from (campaigns.TEMPLATES); it also sets the
    # look of the email.
    template: Mapped[str] = mapped_column(
        String(30), default="recovery", server_default="recovery"
    )
    filters: Mapped[dict] = mapped_column(JSON, default=dict)
    content: Mapped[dict] = mapped_column(JSON, default=dict)
    offer: Mapped[dict] = mapped_column(JSON, default=dict)
    windows: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    audience_built_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # Sending (app.campaign_send): ``status`` goes draft -> sending <-> paused -> sent.
    send_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    send_started_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    send_error: Mapped[str | None] = mapped_column(String(300))
    # Lots (MailingSendLot): while a lot goes out, ``send_lot_id`` is that lot and
    # ``send_limit`` how many guests it may still take; both are None in a send to everyone.
    # ``status`` is ``scheduled`` while lots wait and nothing is going out.
    send_lot_id: Mapped[int | None] = mapped_column(Integer)
    send_limit: Mapped[int | None] = mapped_column(Integer)


class MailingSendLot(Base):
    """Part of a campaign's audience sent at a set time: the next ``size`` guests still to go.

    ``status`` goes scheduled -> sending -> done, or ``cancelled`` (by an operator, by a
    pause or because nobody was left) or ``stopped`` (interrupted by an error or a pause).
    """

    __tablename__ = "mailing_send_lots"
    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(
        ForeignKey("mailing_campaigns.id", ondelete="CASCADE"), index=True
    )
    size: Mapped[int] = mapped_column(Integer)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), default="scheduled")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(String(300))


class MailingRecipient(Base):
    """A guest of a campaign audience, frozen when the audience was built.

    ``status`` is ``included`` or ``excluded``; ``exclusion_reason`` says why a guest is
    left out (no single customer card, no email, no consent, OTA relay address...).
    ``token`` signs the unsubscribe link of this guest's email.
    """

    __tablename__ = "mailing_recipients"
    __table_args__ = (UniqueConstraint("campaign_id", "guest_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(
        ForeignKey("mailing_campaigns.id", ondelete="CASCADE"), index=True
    )
    guest_key: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(255))
    first_name: Mapped[str | None] = mapped_column(String(120))
    avantio_id: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(200))
    language: Mapped[str] = mapped_column(String(10), default="en")
    language_raw: Mapped[str | None] = mapped_column(String(40))
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="included")
    exclusion_reason: Mapped[str | None] = mapped_column(String(30))
    token: Mapped[str] = mapped_column(String(64), unique=True)
    # Delivery of this guest's email: None (not yet), ``sending`` (handed to Brevo, answer
    # not recorded: never sent again), ``sent``, ``failed`` or ``skipped`` (suppressed
    # meanwhile). ``message_id`` is Brevo's, which its webhook events carry.
    send_status: Mapped[str | None] = mapped_column(String(20), index=True)
    message_id: Mapped[str | None] = mapped_column(String(200), index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    send_error: Mapped[str | None] = mapped_column(String(300))
    # The lot that sent this guest's email, if it went in one.
    lot_id: Mapped[int | None] = mapped_column(
        ForeignKey("mailing_send_lots.id", ondelete="SET NULL"), index=True
    )


class MailingEvent(Base):
    """What Brevo reported about a campaign email: delivered, opened, clicked, bounced..."""

    __tablename__ = "mailing_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    # Hash of the event's own fields: Brevo may deliver the same event more than once.
    dedupe_key: Mapped[str] = mapped_column(String(64), unique=True)
    campaign_id: Mapped[int] = mapped_column(
        ForeignKey("mailing_campaigns.id", ondelete="CASCADE"), index=True
    )
    recipient_id: Mapped[int | None] = mapped_column(
        ForeignKey("mailing_recipients.id", ondelete="SET NULL"), index=True
    )
    brevo_campaign_id: Mapped[int | None] = mapped_column(Integer)
    email: Mapped[str] = mapped_column(String(200))
    event: Mapped[str] = mapped_column(String(30))
    url: Mapped[str | None] = mapped_column(String(500))
    reason: Mapped[str | None] = mapped_column(String(300))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    message_id: Mapped[str | None] = mapped_column(String(200))
    # Event of a test email sent to the team: kept apart from the campaign's results.
    test: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class MailingSuppression(Base):
    """An address that must never receive campaigns again (unsubscribe, bounce, manual)."""

    __tablename__ = "mailing_suppressions"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True)
    reason: Mapped[str] = mapped_column(String(30))
    campaign_id: Mapped[int | None] = mapped_column(
        ForeignKey("mailing_campaigns.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
