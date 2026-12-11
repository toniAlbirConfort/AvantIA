"""Sending a campaign from AvantIA, through Brevo's transactional API.

An operator starts the send after confirming how many guests will get it; the worker then
sends the emails in batches (``campaign_send`` jobs), CAMPAIGN_SEND_PER_MINUTE at most.
Instead of everybody at once, an admin can schedule lots (MailingSendLot): the next N guests
still to go, at a set day and time. Guests go in the audience's order, so the lots split it
without overlapping. Each guest gets their own version (app.campaigns.render). Safety rules:

- Nothing is sent to customers unless CAMPAIGN_SENDING_ENABLED is true.
- A guest is marked ``sending`` and committed *before* Brevo is called, so a worker that
  dies mid-call never sends the same guest twice: ``sending`` is never retried.
- The suppression list is checked again just before each email: a guest who unsubscribed
  (or bounced) while the campaign was going out is skipped.
- An error that would fail for everybody (key, limits, Brevo down) pauses the campaign
  and raises a notification; an error of one address marks only that guest.
- Once sending starts or a lot is scheduled, the campaign's texts, dates and audience can no
  longer change: what was reviewed is what goes. Cancelling every lot unlocks it again.
- A lot that finds the campaign paused, or sending switched off, does not go. A pause or an
  error cancels the lots still waiting, so nothing leaves later without a new decision.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.brevo_mail import BrevoMailError, campaign_tags, send_email
from app.campaign_windows import window_availability
from app.campaigns import (
    CampaignError,
    company_name,
    render,
    reply_to_address,
    sender_address,
)
from app.config import get_settings
from app.ingest import enqueue
from app.models import (
    Job,
    MailingCampaign,
    MailingRecipient,
    MailingSendLot,
    MailingSuppression,
)
from app.notifications import clear_condition, raise_condition

logger = logging.getLogger(__name__)
EDITABLE = {"draft"}
JOB_KIND = "campaign_send"
# How far ahead a lot can be scheduled.
MAX_SCHEDULE_DAYS = 90


class SendError(ValueError):
    pass


def notice_key(campaign_id: int) -> str:
    return f"campaign.send_paused:{campaign_id}"


def pending_query(campaign_id: int):
    return select(MailingRecipient).where(
        MailingRecipient.campaign_id == campaign_id,
        MailingRecipient.status == "included",
        MailingRecipient.email.is_not(None),
        MailingRecipient.send_status.is_(None),
    )


def send_summary(db: Session, campaign: MailingCampaign) -> dict:
    """How the send is going: guests per delivery state and those still to go."""
    rows = db.execute(
        select(MailingRecipient.send_status, func.count())
        .where(MailingRecipient.campaign_id == campaign.id,
               MailingRecipient.status == "included")
        .group_by(MailingRecipient.send_status)
    ).all()
    counts = {status or "pending": total for status, total in rows}
    settings = get_settings()
    return {
        "enabled": settings.campaign_sending_enabled and bool(settings.brevo_api_key),
        "sending_enabled": settings.campaign_sending_enabled,
        "brevo_configured": bool(settings.brevo_api_key),
        "per_minute": max(1, settings.campaign_send_per_minute),
        "pending": counts.get("pending", 0),
        "sending": counts.get("sending", 0),
        "sent": counts.get("sent", 0),
        "failed": counts.get("failed", 0),
        "skipped": counts.get("skipped", 0),
        "started_at": campaign.send_started_at,
        "sent_at": campaign.sent_at,
        "error": campaign.send_error,
        "lots": lot_summary(db, campaign),
        "unscheduled": unscheduled_count(db, campaign),
    }


def _pending_count(db: Session, campaign_id: int) -> int:
    return db.scalar(select(func.count()).select_from(pending_query(campaign_id).subquery())) or 0


def _waiting_lots(db: Session, campaign_id: int) -> list[MailingSendLot]:
    return list(db.scalars(
        select(MailingSendLot)
        .where(MailingSendLot.campaign_id == campaign_id, MailingSendLot.status == "scheduled")
        .order_by(MailingSendLot.scheduled_at, MailingSendLot.id)
    ))


def unscheduled_count(db: Session, campaign: MailingCampaign) -> int:
    """Guests still to go that no lot (waiting or going out now) will take."""
    taken = sum(lot.size for lot in _waiting_lots(db, campaign.id))
    if campaign.status == "sending" and campaign.send_limit is not None:
        taken += campaign.send_limit
    elif campaign.status == "sending":
        return 0
    return max(0, _pending_count(db, campaign.id) - taken)


def lot_summary(db: Session, campaign: MailingCampaign) -> list[dict]:
    """Every lot of the campaign, with who went in it or who will go if nothing changes."""
    lots = list(db.scalars(
        select(MailingSendLot).where(MailingSendLot.campaign_id == campaign.id)
        .order_by(MailingSendLot.scheduled_at, MailingSendLot.id)
    ))
    if not lots:
        return []
    sent = dict(db.execute(
        select(MailingRecipient.lot_id, func.count())
        .where(MailingRecipient.campaign_id == campaign.id, MailingRecipient.lot_id.is_not(None),
               MailingRecipient.send_status == "sent")
        .group_by(MailingRecipient.lot_id)
    ).all())
    processed: dict[int, list[str]] = {}
    for lot_id, name in db.execute(
        select(MailingRecipient.lot_id, MailingRecipient.display_name)
        .where(MailingRecipient.campaign_id == campaign.id, MailingRecipient.lot_id.is_not(None))
        .order_by(MailingRecipient.id)
    ):
        processed.setdefault(lot_id, []).append(name)
    # Who the coming lots will take: the guests still to go, in order, the lot going out
    # now first.
    queue = list(db.scalars(
        pending_query(campaign.id).with_only_columns(MailingRecipient.display_name)
        .order_by(MailingRecipient.id)
    ))
    if campaign.status == "sending" and campaign.send_limit:
        queue = queue[campaign.send_limit:]
    items = []
    for number, lot in enumerate(lots, start=1):
        names = processed.get(lot.id, [])
        if lot.status == "scheduled":
            names, queue = queue[:lot.size], queue[lot.size:]
        items.append({
            "id": lot.id, "number": number, "size": lot.size, "status": lot.status,
            "scheduled_at": lot.scheduled_at, "started_at": lot.started_at,
            "finished_at": lot.finished_at, "error": lot.error,
            "sent": sent.get(lot.id, 0), "processed": len(processed.get(lot.id, [])),
            "names": names,
        })
    return items


def assert_editable(campaign: MailingCampaign) -> None:
    if campaign.status == "scheduled" and campaign.send_started_at is None:
        raise SendError(
            "La campaña tiene lotes programados: cancélalos para cambiar sus textos, fechas "
            "o destinatarios"
        )
    if campaign.status not in EDITABLE:
        raise SendError(
            "La campaña ya se ha empezado a enviar: no se pueden cambiar sus textos, fechas "
            "ni destinatarios"
        )


def _schedule(db: Session, campaign: MailingCampaign, *, delay: float = 0) -> None:
    """Queue the next batch, unless one is already waiting (one chain per campaign)."""
    waiting = db.scalar(select(Job.id).where(
        Job.kind == JOB_KIND, Job.status == "pending",
        Job.key.like(f"campaign-send:{campaign.id}:%"),
    ))
    if waiting is not None:
        return
    run_at = datetime.now(UTC) + timedelta(seconds=delay)
    key = f"campaign-send:{campaign.id}:{run_at.timestamp():.3f}"
    enqueue(db, key=key, kind=JOB_KIND, payload={"campaign_id": campaign.id})
    db.flush()
    job = db.scalar(select(Job).where(Job.key == key))
    if job is not None:
        job.run_at = run_at


def _schedule_lot(db: Session, lot: MailingSendLot, run_at: datetime) -> None:
    """Queue the job that starts a lot at its time."""
    key = f"campaign-lot:{lot.id}:{run_at.timestamp():.3f}"
    enqueue(db, key=key, kind=JOB_KIND,
            payload={"campaign_id": lot.campaign_id, "lot_id": lot.id})
    db.flush()
    job = db.scalar(select(Job).where(Job.key == key))
    if job is not None:
        job.run_at = run_at


def _check_ready(db: Session, campaign: MailingCampaign) -> None:
    """Sending is switched on and every email of the campaign can be built."""
    settings = get_settings()
    if not settings.campaign_sending_enabled:
        raise SendError("El envío de campañas está desactivado (CAMPAIGN_SENDING_ENABLED)")
    if not settings.brevo_api_key:
        raise SendError("Falta BREVO_API_KEY: no se puede enviar por Brevo")
    if not sender_address():
        raise SendError("Falta el remitente de las campañas (CAMPAIGN_FROM o SMTP_FROM)")
    first = db.scalar(pending_query(campaign.id).order_by(MailingRecipient.id))
    if first is None:
        raise SendError("No queda ningún destinatario por enviar")
    try:
        render(campaign, language=first.language, recipient=first, hosted_images=True)
    except CampaignError as exc:
        raise SendError(str(exc)) from exc


def start(db: Session, campaign: MailingCampaign, *, user_id: int, expected: int) -> None:
    """Start (or resume) the send. ``expected`` is the count the operator confirmed."""
    if campaign.status == "scheduled":
        raise SendError(
            "La campaña tiene lotes programados: cancélalos para enviar a todos de una vez"
        )
    if campaign.status not in {"draft", "paused"}:
        raise SendError("La campaña ya se está enviando o ya se envió")
    _check_ready(db, campaign)
    pending = _pending_count(db, campaign.id)
    if pending != expected:
        raise SendError(
            f"El número de destinatarios ha cambiado: ahora son {pending}. Revísalo y "
            "vuelve a confirmar"
        )
    now = datetime.now(UTC)
    if campaign.send_started_at is None:
        campaign.send_started_at = now
        campaign.send_started_by_id = user_id
    campaign.status = "sending"
    campaign.send_lot_id = None
    campaign.send_limit = None
    campaign.send_error = None
    campaign.updated_at = now
    clear_condition(db, notice_key(campaign.id))
    _schedule(db, campaign)


def schedule_lot(
    db: Session, campaign: MailingCampaign, *, user_id: int, size: int, at: datetime
) -> MailingSendLot:
    """Schedule the next ``size`` guests still to go for ``at`` (a time with its zone)."""
    if campaign.status == "sent":
        raise SendError("La campaña ya se envió")
    if campaign.status == "sending" and campaign.send_limit is None:
        raise SendError("La campaña se está enviando a todos: no hace falta programar lotes")
    if size < 1:
        raise SendError("El lote debe tener al menos un cliente")
    if at.tzinfo is None:
        raise SendError("Falta la zona horaria de la hora del lote")
    now = datetime.now(UTC)
    if at < now - timedelta(minutes=1):
        raise SendError("Esa hora ya ha pasado")
    if at > now + timedelta(days=MAX_SCHEDULE_DAYS):
        raise SendError(f"Un lote se puede programar como mucho a {MAX_SCHEDULE_DAYS} días")
    _check_ready(db, campaign)
    free = unscheduled_count(db, campaign)
    if size > free:
        raise SendError(
            f"Solo quedan {free} clientes sin lote: programa un lote de {free} o menos"
            if free else "Todos los clientes por enviar ya tienen lote"
        )
    lot = MailingSendLot(
        campaign_id=campaign.id, size=size, scheduled_at=max(at, now), status="scheduled",
        created_by_id=user_id,
    )
    db.add(lot)
    db.flush()
    if campaign.status in {"draft", "paused"}:
        campaign.status = "scheduled"
    campaign.send_error = None
    campaign.updated_at = now
    clear_condition(db, notice_key(campaign.id))
    _schedule_lot(db, lot, lot.scheduled_at)
    return lot


def _idle_status(db: Session, campaign: MailingCampaign) -> str:
    """Status of a campaign with nothing going out: waiting for lots, untouched or halfway."""
    if _waiting_lots(db, campaign.id):
        return "scheduled"
    return "paused" if campaign.send_started_at is not None else "draft"


def cancel_lot(db: Session, campaign: MailingCampaign, lot: MailingSendLot) -> None:
    if lot.campaign_id != campaign.id or lot.status != "scheduled":
        raise SendError("Ese lote ya no está programado")
    lot.status = "cancelled"
    lot.finished_at = datetime.now(UTC)
    db.flush()
    if campaign.status == "scheduled":
        campaign.status = _idle_status(db, campaign)
    campaign.updated_at = datetime.now(UTC)


def _cancel_waiting(db: Session, campaign: MailingCampaign, reason: str) -> int:
    lots = _waiting_lots(db, campaign.id)
    for lot in lots:
        lot.status = "cancelled"
        lot.error = reason[:300]
        lot.finished_at = datetime.now(UTC)
    return len(lots)


def _end_current_lot(db: Session, campaign: MailingCampaign, status: str,
                     error: str | None = None) -> None:
    if campaign.send_lot_id is not None:
        lot = db.get(MailingSendLot, campaign.send_lot_id)
        if lot is not None and lot.status == "sending":
            lot.status = status
            lot.error = error[:300] if error else None
            lot.finished_at = datetime.now(UTC)
    campaign.send_lot_id = None
    campaign.send_limit = None


def pause(db: Session, campaign: MailingCampaign) -> int:
    """Stop the send; the lots still waiting are cancelled. Returns how many."""
    if campaign.status != "sending":
        raise SendError("La campaña no se está enviando")
    _end_current_lot(db, campaign, "stopped", "Pausado por un operador")
    cancelled = _cancel_waiting(db, campaign, "Cancelado al pausar la campaña")
    campaign.status = "paused"
    campaign.updated_at = datetime.now(UTC)
    return cancelled


def _stop(db: Session, campaign: MailingCampaign, error: str) -> None:
    _end_current_lot(db, campaign, "stopped", error)
    cancelled = _cancel_waiting(db, campaign, f"Cancelado porque el envío se detuvo: {error}")
    campaign.status = "paused"
    campaign.send_error = error[:300]
    db.commit()
    lots = f" Se han cancelado {cancelled} lotes programados." if cancelled else ""
    try:
        raise_condition(
            db, "campaign.send_paused", notice_key(campaign.id),
            f"Envío pausado de la campaña «{campaign.name}»",
            f"El envío no pudo seguir y la campaña se ha pausado: {error[:200]}.{lots} "
            "Revisa la causa y reanúdala o vuelve a programar los lotes desde Campañas.",
            f"/campaigns/{campaign.id}",
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not record the paused campaign notification")


def _begin_lot(db: Session, campaign: MailingCampaign, lot_id: int) -> bool:
    """Start a lot whose time has come. False when it must not go (now or ever)."""
    lot = db.get(MailingSendLot, lot_id)
    if lot is None or lot.campaign_id != campaign.id or lot.status != "scheduled":
        return False
    now = datetime.now(UTC)
    if campaign.status == "sending" and campaign.send_limit is not None:
        # The previous lot is still going out: this one waits for it.
        _schedule_lot(db, lot, now + timedelta(seconds=60))
        db.commit()
        return False
    if campaign.status != "scheduled":
        lot.status = "cancelled"
        lot.error = "La campaña no estaba esperando lotes"
        lot.finished_at = now
        db.commit()
        return False
    if not _pending_count(db, campaign.id):
        _cancel_waiting(db, campaign, "Ya no quedaba nadie por enviar")
        campaign.status = "sent"
        campaign.sent_at = campaign.sent_at or now
        db.commit()
        return False
    lot.status = "sending"
    lot.started_at = now
    if campaign.send_started_at is None:
        campaign.send_started_at = now
        campaign.send_started_by_id = lot.created_by_id
    campaign.status = "sending"
    campaign.send_lot_id = lot.id
    campaign.send_limit = lot.size
    campaign.send_error = None
    campaign.updated_at = now
    clear_condition(db, notice_key(campaign.id))
    db.commit()
    return True


def run_batch(db: Session, campaign_id: int, lot_id: int | None = None) -> None:
    """Send the next batch of the campaign and schedule the following one.

    With ``lot_id`` the job starts that lot first (the job queued for its time).
    """
    settings = get_settings()
    campaign = db.get(MailingCampaign, campaign_id)
    if campaign is None:
        return
    if lot_id is not None and not _begin_lot(db, campaign, lot_id):
        return
    if campaign.status != "sending":
        return
    if not settings.campaign_sending_enabled or not settings.brevo_api_key:
        _stop(db, campaign, "El envío de campañas se ha desactivado en la configuración")
        return
    per_minute = max(1, settings.campaign_send_per_minute)
    if campaign.send_limit is not None:
        per_minute = min(per_minute, max(0, campaign.send_limit))
    batch = db.scalars(
        pending_query(campaign.id).order_by(MailingRecipient.id).limit(per_minute)
    ).all() if per_minute else []
    availability = window_availability(db, list(campaign.windows or []))
    name, address, reply_to = company_name(), sender_address(), reply_to_address()
    for recipient in batch:
        db.refresh(campaign)
        if campaign.status != "sending":
            return
        if db.scalar(select(MailingSuppression.id).where(
            func.lower(MailingSuppression.email) == recipient.email.lower()
        )) is not None:
            recipient.send_status = "skipped"
            _take(campaign, recipient)
            db.commit()
            continue
        try:
            email = render(
                campaign, language=recipient.language, recipient=recipient,
                availability=availability, hosted_images=True,
            )
        except CampaignError as exc:
            _stop(db, campaign, str(exc))
            return
        recipient.send_status = "sending"
        _take(campaign, recipient)
        db.commit()
        try:
            message_id = send_email(
                to=recipient.email, subject=email["subject"], html=email["html"],
                text=email["text"], sender_email=address, sender_name=name,
                reply_to=reply_to, tags=campaign_tags(campaign.id),
                unsubscribe_url=email["unsubscribe_url"],
            )
        except BrevoMailError as exc:
            if exc.permanent:
                recipient.send_status = "failed"
                recipient.send_error = str(exc)[:300]
                db.commit()
                continue
            # Brevo did not take it: this guest can safely go in the next attempt.
            recipient.send_status = None
            recipient.lot_id = None
            _stop(db, campaign, str(exc))
            return
        recipient.send_status = "sent"
        recipient.message_id = message_id
        recipient.sent_at = datetime.now(UTC)
        recipient.send_error = None
        db.commit()
    db.refresh(campaign)
    if campaign.status != "sending":
        return
    remaining = _pending_count(db, campaign.id)
    if not remaining:
        _end_current_lot(db, campaign, "done")
        _cancel_waiting(db, campaign, "Ya no quedaba nadie por enviar")
        campaign.status = "sent"
        campaign.sent_at = datetime.now(UTC)
    elif campaign.send_limit is not None and campaign.send_limit <= 0:
        # The lot is complete: the campaign waits for the next one, or for a decision.
        _end_current_lot(db, campaign, "done")
        db.flush()
        campaign.status = _idle_status(db, campaign)
    else:
        _schedule(db, campaign, delay=60)
    db.commit()


def _take(campaign: MailingCampaign, recipient: MailingRecipient) -> None:
    """Count a guest against the lot going out, if any."""
    if campaign.send_lot_id is not None:
        recipient.lot_id = campaign.send_lot_id
        campaign.send_limit = max(0, (campaign.send_limit or 0) - 1)
