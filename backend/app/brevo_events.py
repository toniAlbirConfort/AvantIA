"""Events Brevo reports about the campaign emails AvantIA sends (app.campaign_send).

Brevo webhooks belong to the whole Brevo account, so events of emails AvantIA did not send
(Dania's, for instance) arrive too. An email is AvantIA's when one of its tags is
``avantia-<id>``; every other event is acknowledged and ignored. The transactional
webhook sends the email's tags as a list and Brevo's message id, which identifies the
guest; the marketing one, a single tag. Each event is stored once, even if Brevo delivers
it again. Unsubscribes, spam complaints, hard bounces, blocked and invalid addresses put
the address on the suppression list, so it never gets another campaign; a spam complaint
also raises a notification, because it hurts the reputation of the sending domain.
Unsubscribes made on AvantIA's own page never reach Brevo: the results count them from
the suppression they leave, tied to the campaign.
Events of test emails (tag ``avantia-test``) are stored apart and change nothing.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.brevo_mail import TEST_TAG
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
    "blocked": "blocked", "invalid": "invalid", "invalidemail": "invalid",
    "deferred": "deferred", "error": "error",
}
# Events that keep the address out of every later campaign: suppression reason.
SUPPRESSING = {
    "unsubscribed": "unsubscribe", "spam": "spam", "hard_bounce": "hard_bounce",
    "blocked": "blocked", "invalid": "invalid",
}
# Events whose reason (the receiving server's answer) explains why the email did not arrive.
FAILURES = {"hard_bounce", "soft_bounce", "blocked", "invalid", "deferred", "error"}
# Each recipient's outcome is the strongest event they had, in this order.
OUTCOMES = ("spam", "unsubscribed", "hard_bounce", "blocked", "invalid", "click", "opened",
            "delivered", "soft_bounce", "deferred", "error")


def campaign_from_tag(tag: object) -> int | None:
    match = TAG_RE.search(str(tag or ""))
    return int(match.group(1)) if match else None


def _tags(item: dict) -> str:
    """Every tag of the event as one text: ``tags`` (a list) and ``tag``."""
    tags = item.get("tags")
    listed = " ".join(str(tag) for tag in tags) if isinstance(tags, list) else str(tags or "")
    return f"{listed} {item.get('tag') or ''}"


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
        tags = _tags(item)
        campaign_id = campaign_from_tag(tags)
        test = TEST_TAG in tags.lower()
        message_id = _text(item.get("message-id") or item.get("messageId"), 200)
        email = str(item.get("email") or "").strip().lower()
        campaign = db.get(MailingCampaign, campaign_id) if campaign_id else None
        if event is None or campaign is None or not email:
            ignored += 1
            continue
        occurred = _when(item)
        url = _text(item.get("URL") or item.get("link"), 500)
        key = hashlib.sha256(
            f"{campaign.id}|{item.get('camp_id')}|{message_id}|{email}|{event}|"
            f"{occurred.isoformat()}|{url}"
            .encode()
        ).hexdigest()
        if db.scalar(select(MailingEvent.id).where(MailingEvent.dedupe_key == key)):
            ignored += 1
            continue
        recipient = None
        if not test and message_id:
            recipient = db.scalar(select(MailingRecipient).where(
                MailingRecipient.campaign_id == campaign.id,
                MailingRecipient.message_id == message_id,
            ))
        if not test and recipient is None:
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
            occurred_at=occurred, message_id=message_id, test=test,
        ))
        stored += 1
        if test:
            db.flush()
            continue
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


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def own_unsubscribes(db: Session, campaign_id: int) -> dict[str, datetime]:
    """Addresses that unsubscribed from this campaign's link, with when: email -> moment.

    The unsubscribe page is AvantIA's (app.campaigns.unsubscribe), so these never arrive
    as a Brevo event; the suppression it leaves, tied to the campaign, is the record.
    """
    return {
        email.lower(): created
        for email, created in db.execute(
            select(MailingSuppression.email, MailingSuppression.created_at).where(
                MailingSuppression.campaign_id == campaign_id,
                MailingSuppression.reason == "unsubscribe",
            )
        )
    }


def campaign_stats(db: Session, campaign_id: int) -> dict:
    """People per outcome (each counted once per event type) and the last event."""
    rows = db.execute(
        select(MailingEvent.event, func.count(func.distinct(MailingEvent.email)))
        .where(MailingEvent.campaign_id == campaign_id, MailingEvent.test.is_(False))
        .group_by(MailingEvent.event)
    ).all()
    counts = {event: 0 for event in OUTCOMES}
    counts.update({event: count for event, count in rows if event in counts})
    # Unsubscribes made on AvantIA's own page: Brevo never hears of them.
    own = own_unsubscribes(db, campaign_id)
    if own:
        reported = {
            email.lower() for email in db.scalars(
                select(MailingEvent.email).where(
                    MailingEvent.campaign_id == campaign_id, MailingEvent.test.is_(False),
                    MailingEvent.event == "unsubscribed",
                )
            )
        }
        counts["unsubscribed"] += len(set(own) - reported)
    last = db.scalar(
        select(func.max(MailingEvent.occurred_at)).where(
            MailingEvent.campaign_id == campaign_id, MailingEvent.test.is_(False)
        )
    )
    if own:
        newest = max(own.values())
        last = newest if last is None else max(_aware(last), _aware(newest))
    tests = dict(db.execute(
        select(MailingEvent.event, func.count())
        .where(MailingEvent.campaign_id == campaign_id, MailingEvent.test.is_(True))
        .group_by(MailingEvent.event)
    ).all())
    return {"counts": counts, "last_event_at": last, "tag": f"avantia-{campaign_id}",
            "test_events": tests, "tests": test_messages(db, campaign_id),
            "people": recipient_results(db, campaign_id)}


def recipient_results(db: Session, campaign_id: int) -> list[dict]:
    """What Brevo reported of each guest who was sent the email, strongest outcome first.

    A guest without events yet has outcome None: the email went out and Brevo has not
    said anything about it. Proxy opens (a mail server loading the images on its own) are
    kept as an event but do not count as an opening, as in the totals.
    """
    people: dict[int, dict] = {}
    for row in db.execute(
        select(
            MailingRecipient.id, MailingRecipient.display_name, MailingRecipient.email,
            MailingRecipient.language, MailingRecipient.sent_at,
        ).where(
            MailingRecipient.campaign_id == campaign_id,
            MailingRecipient.send_status == "sent",
        )
    ):
        people[row.id] = {
            "id": row.id, "name": row.display_name, "email": row.email,
            "language": row.language, "sent_at": row.sent_at, "events": [], "links": [],
            "opened_at": None, "clicked_at": None, "reason": None, "last_at": None,
            "unsubscribed_at": None, "unsubscribe_source": None,
        }
    for event in db.scalars(
        select(MailingEvent)
        .where(
            MailingEvent.campaign_id == campaign_id,
            MailingEvent.test.is_(False),
            MailingEvent.recipient_id.is_not(None),
        )
        .order_by(MailingEvent.occurred_at)
    ):
        item = people.get(event.recipient_id)
        if item is None:
            continue
        if event.event not in item["events"]:
            item["events"].append(event.event)
        if event.event == "opened" and item["opened_at"] is None:
            item["opened_at"] = event.occurred_at
        if event.event == "click":
            item["clicked_at"] = item["clicked_at"] or event.occurred_at
            if event.url and event.url not in item["links"]:
                item["links"].append(event.url)
        if event.event == "unsubscribed" and item["unsubscribed_at"] is None:
            item["unsubscribed_at"], item["unsubscribe_source"] = event.occurred_at, "brevo"
        if event.reason and event.event in FAILURES:
            item["reason"] = event.reason
        item["last_at"] = event.occurred_at
    own = own_unsubscribes(db, campaign_id)
    for item in people.values():
        moment = own.get((item["email"] or "").lower())
        if moment is None:
            continue
        if "unsubscribed" not in item["events"]:
            item["events"].append("unsubscribed")
        if item["unsubscribe_source"] is None:
            # Brevo tracks the links inside the email: a click on the unsubscribe link means
            # the guest used it; none means the mail program's own button (List-Unsubscribe),
            # which posts to AvantIA without opening anything.
            used_link = any("/unsubscribe/" in link for link in item["links"])
            item["unsubscribed_at"] = moment
            item["unsubscribe_source"] = "link" if used_link else "mail_button"
        if item["last_at"] is None or _aware(item["last_at"]) < _aware(moment):
            item["last_at"] = moment
    rank = {name: index for index, name in enumerate(OUTCOMES)}
    for item in people.values():
        item["outcome"] = next((name for name in OUTCOMES if name in item["events"]), None)
    return sorted(
        people.values(),
        key=lambda item: (rank.get(item["outcome"], len(OUTCOMES)), (item["name"] or "").lower()),
    )


def test_messages(db: Session, campaign_id: int, limit: int = 20) -> list[dict]:
    """Each test email sent to the team, newest first, with what Brevo reported of it."""
    messages: dict[str, dict] = {}
    for event in db.scalars(
        select(MailingEvent)
        .where(MailingEvent.campaign_id == campaign_id, MailingEvent.test.is_(True))
        .order_by(MailingEvent.occurred_at)
    ):
        item = messages.setdefault(event.message_id or event.email, {
            "email": event.email, "first_at": event.occurred_at, "last_at": event.occurred_at,
            "events": [], "links": [],
        })
        item["last_at"] = event.occurred_at
        if event.event not in item["events"]:
            item["events"].append(event.event)
        if event.url and event.url not in item["links"]:
            item["links"].append(event.url)
    ordered = sorted(messages.values(), key=lambda item: item["first_at"], reverse=True)
    for item in ordered:
        item["outcome"] = next((name for name in OUTCOMES if name in item["events"]), None)
    return ordered[:limit]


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
    # Unsubscribed on AvantIA's page from the campaign each recipient belongs to.
    for recipient_id in db.scalars(
        select(MailingRecipient.id)
        .join(MailingSuppression, (MailingSuppression.campaign_id == MailingRecipient.campaign_id)
              & (func.lower(MailingSuppression.email) == func.lower(MailingRecipient.email)))
        .where(MailingRecipient.id.in_(recipient_ids), MailingSuppression.reason == "unsubscribe")
    ):
        seen.setdefault(recipient_id, set()).add("unsubscribed")
    return {
        recipient_id: next(event for event in OUTCOMES if event in events)
        for recipient_id, events in seen.items()
        if any(event in OUTCOMES for event in events)
    }
