"""Sending a campaign from AvantIA, through Brevo's transactional API.

An operator starts the send after confirming how many guests will get it; the worker then
sends the emails in batches (``campaign_send`` jobs), CAMPAIGN_SEND_PER_MINUTE at most.
Each guest gets their own version (app.campaigns.render). Safety rules:

- Nothing is sent to customers unless CAMPAIGN_SENDING_ENABLED is true.
- A guest is marked ``sending`` and committed *before* Brevo is called, so a worker that
  dies mid-call never sends the same guest twice: ``sending`` is never retried.
- The suppression list is checked again just before each email: a guest who unsubscribed
  (or bounced) while the campaign was going out is skipped.
- An error that would fail for everybody (key, limits, Brevo down) pauses the campaign
  and raises a notification; an error of one address marks only that guest.
- Once sending starts, the campaign's texts, dates and audience can no longer change.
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
from app.models import Job, MailingCampaign, MailingRecipient, MailingSuppression
from app.notifications import clear_condition, raise_condition

logger = logging.getLogger(__name__)
EDITABLE = {"draft"}
JOB_KIND = "campaign_send"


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
    }


def assert_editable(campaign: MailingCampaign) -> None:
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


def start(db: Session, campaign: MailingCampaign, *, user_id: int, expected: int) -> None:
    """Start (or resume) the send. ``expected`` is the count the operator confirmed."""
    settings = get_settings()
    if not settings.campaign_sending_enabled:
        raise SendError("El envío de campañas está desactivado (CAMPAIGN_SENDING_ENABLED)")
    if not settings.brevo_api_key:
        raise SendError("Falta BREVO_API_KEY: no se puede enviar por Brevo")
    if not sender_address():
        raise SendError("Falta el remitente de las campañas (CAMPAIGN_FROM o SMTP_FROM)")
    if campaign.status not in {"draft", "paused"}:
        raise SendError("La campaña ya se está enviando o ya se envió")
    if not campaign.windows:
        raise SendError("La campaña no ofrece fechas: añádelas en «Fechas libres»")
    pending = db.scalar(select(func.count()).select_from(pending_query(campaign.id).subquery()))
    if not pending:
        raise SendError("No queda ningún destinatario por enviar")
    if pending != expected:
        raise SendError(
            f"El número de destinatarios ha cambiado: ahora son {pending}. Revísalo y "
            "vuelve a confirmar"
        )
    # Every language the audience needs must render without errors before anything goes.
    first = db.scalar(pending_query(campaign.id).order_by(MailingRecipient.id))
    try:
        render(campaign, language=first.language, recipient=first, hosted_images=True)
    except CampaignError as exc:
        raise SendError(str(exc)) from exc
    now = datetime.now(UTC)
    if campaign.status == "draft":
        campaign.send_started_at = now
        campaign.send_started_by_id = user_id
    campaign.status = "sending"
    campaign.send_error = None
    campaign.updated_at = now
    clear_condition(db, notice_key(campaign.id))
    _schedule(db, campaign)


def pause(campaign: MailingCampaign) -> None:
    if campaign.status != "sending":
        raise SendError("La campaña no se está enviando")
    campaign.status = "paused"
    campaign.updated_at = datetime.now(UTC)


def _stop(db: Session, campaign: MailingCampaign, error: str) -> None:
    campaign.status = "paused"
    campaign.send_error = error[:300]
    db.commit()
    try:
        raise_condition(
            db, "campaign.send_paused", notice_key(campaign.id),
            f"Envío pausado de la campaña «{campaign.name}»",
            f"Brevo no aceptó el envío y la campaña se ha pausado: {error[:200]}. "
            "Revisa la causa y reanúdala desde Campañas.",
            f"/campaigns/{campaign.id}",
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not record the paused campaign notification")


def run_batch(db: Session, campaign_id: int) -> None:
    """Send the next batch of the campaign and schedule the following one."""
    settings = get_settings()
    campaign = db.get(MailingCampaign, campaign_id)
    if campaign is None or campaign.status != "sending":
        return
    if not settings.campaign_sending_enabled or not settings.brevo_api_key:
        _stop(db, campaign, "El envío de campañas se ha desactivado en la configuración")
        return
    per_minute = max(1, settings.campaign_send_per_minute)
    batch = db.scalars(
        pending_query(campaign.id).order_by(MailingRecipient.id).limit(per_minute)
    ).all()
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
            _stop(db, campaign, str(exc))
            return
        recipient.send_status = "sent"
        recipient.message_id = message_id
        recipient.sent_at = datetime.now(UTC)
        recipient.send_error = None
        db.commit()
    remaining = db.scalar(select(func.count()).select_from(pending_query(campaign.id).subquery()))
    if remaining:
        _schedule(db, campaign, delay=60)
    else:
        campaign.status = "sent"
        campaign.sent_at = datetime.now(UTC)
    db.commit()
