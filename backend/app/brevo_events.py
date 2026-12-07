"""Campaign events that Brevo sends to AvantIA's webhook.

Marketing webhooks belong to the whole Brevo account, so events of campaigns AvantIA did
not prepare (Dania's, for instance) arrive too. A campaign is AvantIA's when its Brevo tag
is ``avantia-<id>``; every other event is acknowledged and ignored. Each event is stored
once, even if Brevo delivers it again. Unsubscribes, spam complaints and hard bounces put
the address on the suppression list, so it never gets another campaign; a spam complaint
also raises a notification, because it hurts the reputation of the sending domain.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import MailingCampaign, MailingEvent, MailingRecipient, MailingSuppression
from app.notifications import record_event

TAG_RE = re.compile(r"\bavantia-(\d+)\b", re.IGNORECASE)
# Brevo names an event differently in the payload and in the API: one name each here.
EVENTS = {
    "delivered": "delivered", "opened": "opened", "uniqueopened": "opened",
    "proxyopen": "proxy_open", "click": "click", "clicked": "click",
    "hardbounce": "hard_bounce", "softbounce": "soft_bounce",
    "unsubscribe": "unsubscribed", "unsubscribed": "unsubscribed",
    "spam": "spam", "complaint": "spam",
}
# Events that keep the address out of every later campaign: suppression reason.
SUPPRESSING = {"unsubscribed": "unsubscribe", "spam": "spam", "hard_bounce": "hard_bounce"}
# Each recipient's outcome is the strongest event they had, in this order.
OUTCOMES = ("spam", "unsubscribed", "hard_bounce", "click", "opened", "delivered",
            "soft_bounce")


def campaign_from_tag(tag: object) -> int | None:
    match = TAG_RE.search(str(tag or ""))
    return int(match.group(1)) if match else None


def _when(item: dict) -> datetime:
    for key in ("ts_event", "ts", "ts_epoch"):
        value = item.get(key)
        if isinstance(value, int | float) and value > 0:
            # ts_epoch comes in milliseconds.
            seconds = value / 1000 if value > 10**11 else value
            return datetime.fromtimestamp(seconds, UTC)
    return datetime.now(UTC)


def _text(value: object, limit: int) -> str | None:
    text = str(value or "").strip()
    return text[:limit] or None


def ingest(db: Session, payload: object) -> dict[str, int]:
    """Store the events of AvantIA's campaigns; return how many were stored and ignored."""
    items = payload if isinstance(payload, list) else [payload]
    stored = ignored = 0
    spam: dict[int, int] = {}
    for item in items:
        if not isinstance(item, dict):
            ignored += 1
            continue
        event = EVENTS.get(re.sub(r"[^a-z]", "", str(item.get("event") or "").lower()))
        campaign_id = campaign_from_tag(item.get("tag"))
        email = str(item.get("email") or "").strip().lower()
        campaign = db.get(MailingCampaign, campaign_id) if campaign_id else None
        if event is None or campaign is None or not email:
            ignored += 1
            continue
        occurred = _when(item)
        url = _text(item.get("URL") or item.get("link"), 500)
        key = hashlib.sha256(
            f"{campaign.id}|{item.get('camp_id')}|{email}|{event}|{occurred.isoformat()}|{url}"
            .encode()
        ).hexdigest()
        if db.scalar(select(MailingEvent.id).where(MailingEvent.dedupe_key == key)):
            ignored += 1
            continue
        recipient = db.scalar(select(MailingRecipient).where(
            MailingRecipient.campaign_id == campaign.id,
            func.lower(MailingRecipient.email) == email,
        ))
        camp_id = item.get("camp_id")
        db.add(MailingEvent(
            dedupe_key=key, campaign_id=campaign.id,
            recipient_id=recipient.id if recipient else None,
            brevo_campaign_id=camp_id if isinstance(camp_id, int) else None,
            email=email, event=event, url=url, reason=_text(item.get("reason"), 300),
            occurred_at=occurred,
        ))
        stored += 1
        if event in SUPPRESSING and db.scalar(
            select(MailingSuppression.id).where(func.lower(MailingSuppression.email) == email)
        ) is None:
            db.add(MailingSuppression(
                email=email, reason=SUPPRESSING[event], campaign_id=campaign.id
            ))
        if event == "spam":
            spam[campaign.id] = spam.get(campaign.id, 0) + 1
        db.flush()
    for campaign_id, count in spam.items():
        campaign = db.get(MailingCampaign, campaign_id)
        for _ in range(count):
            record_event(
                db, "campaign.spam_complaint", f"campaign.spam:{campaign_id}",
                f"Queja de spam en la campaña «{campaign.name}»",
                "Un cliente ha marcado el email como spam. Ya no recibirá más campañas. "
                "Muchas quejas dañan la reputación del dominio: revisa la audiencia y el "
                "texto antes del próximo envío.",
                f"/campaigns/{campaign_id}",
            )
    return {"stored": stored, "ignored": ignored}


def campaign_stats(db: Session, campaign_id: int) -> dict:
    """People per outcome (each counted once per event type) and the last event."""
    rows = db.execute(
        select(MailingEvent.event, func.count(func.distinct(MailingEvent.email)))
        .where(MailingEvent.campaign_id == campaign_id)
        .group_by(MailingEvent.event)
    ).all()
    counts = {event: 0 for event in OUTCOMES}
    counts.update({event: count for event, count in rows if event in counts})
    last = db.scalar(
        select(func.max(MailingEvent.occurred_at)).where(MailingEvent.campaign_id == campaign_id)
    )
    return {"counts": counts, "last_event_at": last, "tag": f"avantia-{campaign_id}"}


def recipient_outcomes(db: Session, recipient_ids: list[int]) -> dict[int, str]:
    """The strongest event of each recipient, for the list of recipients."""
    if not recipient_ids:
        return {}
    seen: dict[int, set[str]] = {}
    for recipient_id, event in db.execute(
        select(MailingEvent.recipient_id, MailingEvent.event)
        .where(MailingEvent.recipient_id.in_(recipient_ids))
        .distinct()
    ):
        seen.setdefault(recipient_id, set()).add(event)
    return {
        recipient_id: next(event for event in OUTCOMES if event in events)
        for recipient_id, events in seen.items()
        if any(event in OUTCOMES for event in events)
    }
