"""HTTP endpoints of the win-back campaigns (see app/campaigns.py).

Campaigns are prepared, their audience frozen and every email previewed here. Sending is
started here too, but the emails leave from the worker through Brevo (app.campaign_send).
The public endpoints are the unsubscribe link, the email images and Brevo's webhook.
"""

from __future__ import annotations

import hmac
import json
from datetime import UTC, date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.auth import admin_user, current_user
from app.brevo_events import campaign_stats, ingest, recipient_outcomes
from app.brevo_mail import BrevoMailError, campaign_tags, send_email
from app.campaign_send import (
    SendError,
    assert_editable,
    cancel_lot,
    pause,
    schedule_lot,
    send_summary,
    start,
)
from app.campaign_windows import (
    WindowError,
    apartments,
    suggest_windows,
    validate_windows,
    window_availability,
)
from app.campaigns import (
    DEFAULT_TEMPLATE,
    EXCLUSION_REASONS,
    FALLBACK_LANGUAGE,
    LANGUAGE_NAMES,
    LANGUAGES,
    PUBLIC_ASSETS,
    TEMPLATES,
    VARIABLES,
    CampaignError,
    audience_summary,
    build_audience,
    company_name,
    default_name,
    default_offer,
    render,
    reply_to_address,
    sender,
    sender_address,
    unsubscribe,
    unsubscribe_page,
    validate_content,
    validate_offer,
)
from app.config import get_settings
from app.db import get_db
from app.integrations import campaign_test_addresses, smtp_send_campaign_test
from app.models import AuditEvent, MailingCampaign, MailingRecipient, MailingSendLot, User

router = APIRouter()
Db = Annotated[Session, Depends(get_db)]
Operator = Annotated[User, Depends(current_user)]
Admin = Annotated[User, Depends(admin_user)]


class FiltersIn(BaseModel):
    target_year: int | None = Field(default=None, ge=2000, le=2100)
    base_years: list[int] = Field(default_factory=list, max_length=12)
    min_stays: int = Field(default=1, ge=1, le=20)
    channel: str | None = Field(default=None, max_length=40)
    contact: Literal["any", "email", "phone", "opt_in"] = "any"
    q: str = Field(default="", max_length=150)
    month_from: int | None = Field(default=None, ge=1, le=12)
    month_to: int | None = Field(default=None, ge=1, le=12)


Template = Literal["recovery", "escape", "escape_postcard"]


class CampaignIn(BaseModel):
    name: str | None = Field(default=None, max_length=150)
    template: Template = DEFAULT_TEMPLATE
    filters: FiltersIn


class CampaignPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    template: Template | None = None
    content: dict[str, dict[str, str]] | None = None
    offer: dict[str, str] | None = None
    windows: list[dict[str, str]] | None = Field(default=None, max_length=50)


class RecipientPatch(BaseModel):
    excluded: bool


def _campaign(db: Session, campaign_id: int) -> MailingCampaign:
    campaign = db.get(MailingCampaign, campaign_id)
    if campaign is None:
        raise HTTPException(404, "Campaña no encontrada")
    return campaign


def _editable(db: Session, campaign_id: int) -> MailingCampaign:
    """A campaign whose texts, dates and audience can still change: not sent yet."""
    campaign = _campaign(db, campaign_id)
    try:
        assert_editable(campaign)
    except SendError as exc:
        raise HTTPException(409, str(exc)) from exc
    return campaign


def _window_status(db: Session, windows: list[dict]) -> list[dict]:
    availability = window_availability(db, windows)
    return [
        {
            **item,
            "free_units": len(availability.get(item["id"], {}).get("free", ())),
            "units": availability.get(item["id"], {}).get("units", 0),
        }
        for item in windows
    ]


def _detail(db: Session, campaign: MailingCampaign) -> dict:
    author = db.get(User, campaign.created_by_id) if campaign.created_by_id else None
    return {
        "id": campaign.id,
        "name": campaign.name,
        "status": campaign.status,
        "template": campaign.template,
        "filters": campaign.filters,
        "content": campaign.content,
        "offer": campaign.offer,
        "windows": _window_status(db, list(campaign.windows or [])),
        "created_by": author.username if author else None,
        "created_at": campaign.created_at,
        "updated_at": campaign.updated_at,
        "audience_built_at": campaign.audience_built_at,
        "audience": audience_summary(db, campaign),
        "brevo": campaign_stats(db, campaign.id),
        "send": send_summary(db, campaign),
        "sender": sender(),
        "apartments": apartments(db),
        "test_to": get_settings().campaign_test_to,
        "languages": [{"code": code, "label": LANGUAGE_NAMES[code]} for code in LANGUAGES],
        "fallback_language": FALLBACK_LANGUAGE,
        "variables": [{"name": name, "label": label} for name, label in VARIABLES.items()],
        "defaults": TEMPLATES.get(campaign.template, TEMPLATES[DEFAULT_TEMPLATE])["content"],
        "templates": [
            {"code": code, "label": item["label"], "content": item["content"]}
            for code, item in TEMPLATES.items()
        ],
    }


def _audit(db: Session, user: User, action: str, campaign: MailingCampaign, **detail) -> None:
    db.add(AuditEvent(
        actor_user_id=user.id, action=action,
        detail={"campaign_id": campaign.id, "name": campaign.name, **detail},
    ))


@router.get("/api/campaigns")
def list_campaigns(db: Db, user: Operator) -> dict:
    campaigns = db.scalars(
        select(MailingCampaign).order_by(MailingCampaign.updated_at.desc())
    ).all()
    counts: dict[int, dict[str, int]] = {}
    for campaign_id, status, total in db.execute(
        select(MailingRecipient.campaign_id, MailingRecipient.status, func.count())
        .group_by(MailingRecipient.campaign_id, MailingRecipient.status)
    ):
        counts.setdefault(campaign_id, {})[status] = total
    authors = dict(db.execute(select(User.id, User.username)).all())
    return {"items": [
        {
            "id": item.id, "name": item.name, "status": item.status,
            "template": item.template, "filters": item.filters,
            "languages": sorted(item.content or {}),
            "offer": item.offer,
            "included": counts.get(item.id, {}).get("included", 0),
            "candidates": sum(counts.get(item.id, {}).values()),
            "created_by": authors.get(item.created_by_id),
            "created_at": item.created_at, "updated_at": item.updated_at,
        }
        for item in campaigns
    ]}


@router.post("/api/campaigns")
def create_campaign(payload: CampaignIn, db: Db, user: Operator) -> dict:
    filters = payload.filters.model_dump()
    filters["target_year"] = filters["target_year"] or date.today().year
    if not filters["base_years"]:
        raise HTTPException(400, "Marca al menos un año en «Se alojaron en»")
    campaign = MailingCampaign(
        name=(payload.name or "").strip() or default_name(filters, payload.template),
        status="draft",
        template=payload.template,
        filters=filters,
        content={
            code: dict(fields)
            for code, fields in TEMPLATES[payload.template]["content"].items()
        },
        offer=default_offer(),
        windows=[],
        created_by_id=user.id,
    )
    db.add(campaign)
    db.flush()
    try:
        build_audience(db, campaign)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc
    _audit(
        db, user, "campaign.created", campaign, template=payload.template,
        filters=filters | {"q": bool(filters["q"])},
    )
    db.commit()
    return _detail(db, campaign)


@router.get("/api/campaigns/{campaign_id}")
def get_campaign(campaign_id: int, db: Db, user: Operator) -> dict:
    return _detail(db, _campaign(db, campaign_id))


@router.patch("/api/campaigns/{campaign_id}")
def update_campaign(campaign_id: int, payload: CampaignPatch, db: Db, user: Operator) -> dict:
    campaign = _editable(db, campaign_id)
    try:
        if payload.name is not None:
            campaign.name = payload.name.strip()
        if payload.template is not None:
            campaign.template = payload.template
        if payload.content is not None:
            campaign.content = validate_content(payload.content)
        if payload.offer is not None:
            campaign.offer = validate_offer(payload.offer)
        if payload.windows is not None:
            campaign.windows = validate_windows(payload.windows)
    except (CampaignError, WindowError) as exc:
        raise HTTPException(400, str(exc)) from exc
    campaign.updated_at = datetime.now(UTC)
    _audit(db, user, "campaign.updated", campaign)
    db.commit()
    return _detail(db, campaign)


@router.post("/api/campaigns/{campaign_id}/audience")
def rebuild_audience(campaign_id: int, db: Db, user: Operator) -> dict:
    campaign = _editable(db, campaign_id)
    try:
        build_audience(db, campaign)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc
    _audit(db, user, "campaign.audience_built", campaign)
    db.commit()
    return _detail(db, campaign)


@router.delete("/api/campaigns/{campaign_id}")
def delete_campaign(campaign_id: int, db: Db, user: Operator) -> dict:
    campaign = _campaign(db, campaign_id)
    if campaign.status != "draft":
        # Its emails carry unsubscribe links that must keep working.
        raise HTTPException(409, "Una campaña enviada o en envío no se puede borrar")
    _audit(db, user, "campaign.deleted", campaign)
    db.query(MailingRecipient).filter(MailingRecipient.campaign_id == campaign.id).delete()
    db.delete(campaign)
    db.commit()
    return {"ok": True}


@router.get("/api/campaigns/{campaign_id}/windows/suggestions")
def window_suggestions(
    campaign_id: int, db: Db, user: Operator,
    kind: Literal["weeks", "escapes"] = Query(default="weeks"),
) -> dict:
    """Free weeks or short breaks of the campaign's months (one season if they wrap)."""
    campaign = _campaign(db, campaign_id)
    filters = campaign.filters or {}
    return suggest_windows(
        db, int(filters.get("target_year") or date.today().year),
        month_from=filters.get("month_from"), month_to=filters.get("month_to"), kind=kind,
    )


def _recipient_view(row: MailingRecipient, outcome: str | None = None) -> dict:
    return {
        "outcome": outcome,
        "id": row.id, "display_name": row.display_name, "first_name": row.first_name,
        "email": row.email, "language": row.language, "language_raw": row.language_raw,
        "status": row.status, "exclusion_reason": row.exclusion_reason,
        "exclusion_label": EXCLUSION_REASONS.get(row.exclusion_reason or ""),
        "avantio_id": row.avantio_id, **(row.data or {}),
        "send_status": row.send_status, "sent_at": row.sent_at, "send_error": row.send_error,
    }


@router.get("/api/campaigns/{campaign_id}/recipients")
def campaign_recipients(
    campaign_id: int,
    db: Db,
    user: Operator,
    status: Literal["included", "excluded", "all"] = "included",
    reason: str | None = Query(default=None, max_length=30),
    language: str | None = Query(default=None, max_length=10),
    q: str = Query(default="", max_length=150),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    campaign = _campaign(db, campaign_id)
    query = select(MailingRecipient).where(MailingRecipient.campaign_id == campaign.id)
    if status != "all":
        query = query.where(MailingRecipient.status == status)
    if reason:
        query = query.where(MailingRecipient.exclusion_reason == reason)
    if language:
        query = query.where(MailingRecipient.language == language)
    if q.strip():
        needle = f"%{q.strip().lower()}%"
        query = query.where(or_(
            func.lower(MailingRecipient.display_name).like(needle),
            func.lower(MailingRecipient.email).like(needle),
        ))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(query.order_by(MailingRecipient.id).offset(offset).limit(limit)).all()
    outcomes = recipient_outcomes(db, [row.id for row in rows])
    return {"items": [_recipient_view(row, outcomes.get(row.id)) for row in rows],
            "total": total,
            "offset": offset, "limit": limit}


@router.patch("/api/campaigns/{campaign_id}/recipients/{recipient_id}")
def update_recipient(
    campaign_id: int, recipient_id: int, payload: RecipientPatch, db: Db, user: Operator
) -> dict:
    campaign = _editable(db, campaign_id)
    row = db.get(MailingRecipient, recipient_id)
    if row is None or row.campaign_id != campaign.id:
        raise HTTPException(404, "Destinatario no encontrado")
    if payload.excluded and row.status == "included":
        row.status, row.exclusion_reason = "excluded", "manual"
    elif not payload.excluded and row.exclusion_reason == "manual":
        duplicate = db.scalar(
            select(MailingRecipient.id).where(
                MailingRecipient.campaign_id == campaign.id,
                MailingRecipient.status == "included",
                MailingRecipient.email == row.email,
            )
        )
        if duplicate:
            raise HTTPException(400, "Otro destinatario de la campaña ya tiene ese email")
        row.status, row.exclusion_reason = "included", None
    elif not payload.excluded:
        raise HTTPException(
            400, "Solo se pueden volver a incluir los huéspedes excluidos a mano"
        )
    campaign.updated_at = datetime.now(UTC)
    _audit(db, user, "campaign.recipient_" + ("excluded" if payload.excluded else "included"),
           campaign, recipient_id=row.id)
    db.commit()
    return {
        "recipient": _recipient_view(row), "audience": audience_summary(db, campaign),
        "send": send_summary(db, campaign),
    }


@router.get("/api/campaigns/{campaign_id}/preview")
def preview_campaign(
    campaign_id: int,
    db: Db,
    user: Operator,
    language: str = Query(default=FALLBACK_LANGUAGE, max_length=10),
    recipient_id: int | None = None,
) -> dict:
    campaign = _campaign(db, campaign_id)
    recipient = None
    if recipient_id is not None:
        recipient = db.get(MailingRecipient, recipient_id)
        if recipient is None or recipient.campaign_id != campaign.id:
            raise HTTPException(404, "Destinatario no encontrado")
    elif language not in LANGUAGES:
        raise HTTPException(400, "Idioma no admitido")
    availability = window_availability(db, list(campaign.windows or []))
    try:
        return render(campaign, language=language, recipient=recipient, availability=availability)
    except CampaignError as exc:
        raise HTTPException(400, str(exc)) from exc


class SampleGuestIn(BaseModel):
    first_name: str | None = Field(default=None, max_length=120)
    # One of our apartments (its id), so its free dates show as in a real guest's email.
    last_property_id: str | None = Field(default=None, max_length=40)
    last_property_name: str | None = Field(default=None, max_length=150)
    last_stay_start: date | None = None
    stays: int | None = Field(default=None, ge=1, le=99)
    months: list[int] | None = Field(default=None, max_length=12)

    def model_dump(self, **kwargs) -> dict:
        data = super().model_dump(**kwargs)
        if "last_stay_start" in data:
            data["last_stay_start"] = data["last_stay_start"].isoformat()
        if "months" in data:
            data["months"] = sorted({month for month in data["months"] if 1 <= month <= 12})
        if data.get("last_property_name") == "":
            data["property_name"] = ""  # No apartment: the email's generic wording.
        return data


class PreviewIn(BaseModel):
    """Unsaved changes, so the preview follows the editor before the operator saves."""

    content: dict[str, dict[str, str]]
    offer: dict[str, str]
    windows: list[dict[str, str]] = Field(default_factory=list, max_length=50)
    language: str = Field(default=FALLBACK_LANGUAGE, max_length=10)
    recipient_id: int | None = None
    # The proposed texts chosen in the editor: they also set the look of the email.
    template: Template | None = None
    # Size of the apartment of the sample guest, to check the line of each size.
    sample_bedrooms: int | None = Field(default=None, ge=1, le=3)
    # The example guest's own data, to check each variable (an empty name included).
    sample: SampleGuestIn | None = None

    def sample_guest(self, db: Session) -> dict | None:
        if not self.sample:
            return None
        guest = self.sample.model_dump(exclude_none=True)
        if guest.get("last_property_id"):
            found = next(
                (item for item in apartments(db) if item["id"] == guest["last_property_id"]),
                None,
            )
            if found is None:
                raise HTTPException(400, "Ese alojamiento no está entre los apartamentos")
            guest["last_property_name"] = guest["property_name"] = found["name"]
            guest["property_id"] = found["id"]
        return guest


@router.post("/api/campaigns/{campaign_id}/preview")
def preview_draft(campaign_id: int, payload: PreviewIn, db: Db, user: Operator) -> dict:
    campaign = _campaign(db, campaign_id)
    try:
        draft = MailingCampaign(
            id=campaign.id, name=campaign.name,
            template=payload.template or campaign.template,
            content=validate_content(payload.content), offer=validate_offer(payload.offer),
            windows=validate_windows(payload.windows),
        )
    except (CampaignError, WindowError) as exc:
        raise HTTPException(400, str(exc)) from exc
    recipient = None
    if payload.recipient_id is not None:
        recipient = db.get(MailingRecipient, payload.recipient_id)
        if recipient is None or recipient.campaign_id != campaign.id:
            raise HTTPException(404, "Destinatario no encontrado")
    elif payload.language not in LANGUAGES:
        raise HTTPException(400, "Idioma no admitido")
    availability = window_availability(db, draft.windows)
    try:
        return render(
            draft, language=payload.language, recipient=recipient, availability=availability,
            sample_bedrooms=payload.sample_bedrooms, sample_guest=payload.sample_guest(db),
        )
    except CampaignError as exc:
        raise HTTPException(400, str(exc)) from exc


class TestSendIn(PreviewIn):
    to: str = Field(min_length=3, max_length=300)


@router.post("/api/campaigns/{campaign_id}/test-send")
def send_test(campaign_id: int, payload: TestSendIn, db: Db, user: Operator) -> dict:
    """Send the email shown in the preview to an internal address, marked as a test."""
    campaign = _campaign(db, campaign_id)
    try:
        draft = MailingCampaign(
            id=campaign.id, name=campaign.name,
            template=payload.template or campaign.template,
            content=validate_content(payload.content), offer=validate_offer(payload.offer),
            windows=validate_windows(payload.windows),
        )
    except (CampaignError, WindowError) as exc:
        raise HTTPException(400, str(exc)) from exc
    recipient = None
    if payload.recipient_id is not None:
        recipient = db.get(MailingRecipient, payload.recipient_id)
        if recipient is None or recipient.campaign_id != campaign.id:
            raise HTTPException(404, "Destinatario no encontrado")
    elif payload.language not in LANGUAGES:
        raise HTTPException(400, "Idioma no admitido")
    try:
        email = render(
            draft, language=payload.language, recipient=recipient,
            availability=window_availability(db, draft.windows), test=True,
            sample_bedrooms=payload.sample_bedrooms, sample_guest=payload.sample_guest(db),
        )
    except CampaignError as exc:
        raise HTTPException(400, str(exc)) from exc
    subject = f"[PRUEBA] {email['subject']}"
    via = "brevo" if get_settings().brevo_api_key else "smtp"
    if via == "brevo":
        # The same path as the real send, so Brevo's events of the test reach the webhook.
        try:
            addresses = campaign_test_addresses(payload.to)
        except RuntimeError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not addresses:
            raise HTTPException(400, "Indica la dirección de prueba")
        hosted = render(
            draft, language=payload.language, recipient=recipient,
            availability=window_availability(db, draft.windows), test=True,
            sample_bedrooms=payload.sample_bedrooms, sample_guest=payload.sample_guest(db),
            hosted_images=True,
        )
        try:
            for address in addresses:
                send_email(
                    to=address, subject=subject, html=hosted["html"], text=hosted["text"],
                    sender_email=sender_address(), sender_name=company_name(),
                    reply_to=reply_to_address(), tags=campaign_tags(campaign.id, test=True),
                    # Also tries the unsubscribe header; the test link unsubscribes nobody.
                    unsubscribe_url=hosted["unsubscribe_url"],
                )
        except BrevoMailError as exc:
            raise HTTPException(502, str(exc)) from exc
    else:
        try:
            smtp_send_campaign_test(
                to=payload.to, subject=subject, text=email["text"], html_body=email["html"]
            )
        except RuntimeError as exc:
            raise HTTPException(400, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(502, "El servidor de correo no aceptó el envío") from exc
    _audit(db, user, "campaign.test_sent", campaign, to=payload.to, via=via,
           recipient_id=payload.recipient_id, language=email["language"])
    db.commit()
    return {"ok": True, "to": payload.to, "subject": subject, "language": email["language"],
            "via": via}


class SendIn(BaseModel):
    # The number of guests the operator confirmed: the send is refused if it changed.
    expected: int = Field(ge=1)


@router.post("/api/campaigns/{campaign_id}/send")
def send_campaign(campaign_id: int, payload: SendIn, db: Db, user: Admin) -> dict:
    """Start or resume the send to the customers. The worker sends the emails."""
    campaign = _campaign(db, campaign_id)
    resumed = campaign.status == "paused"
    try:
        start(db, campaign, user_id=user.id, expected=payload.expected)
    except SendError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc
    _audit(db, user, "campaign.send_resumed" if resumed else "campaign.send_started",
           campaign, recipients=payload.expected)
    db.commit()
    return _detail(db, campaign)


@router.post("/api/campaigns/{campaign_id}/pause")
def pause_campaign(campaign_id: int, db: Db, user: Operator) -> dict:
    """Stop the send after the email in progress; it can be resumed later."""
    campaign = _campaign(db, campaign_id)
    try:
        cancelled = pause(db, campaign)
    except SendError as exc:
        raise HTTPException(400, str(exc)) from exc
    _audit(db, user, "campaign.send_paused", campaign, cancelled_lots=cancelled)
    db.commit()
    return _detail(db, campaign)


class LotIn(BaseModel):
    # How many of the guests still to go, in the audience's order, and when (with its zone).
    size: int = Field(ge=1, le=100_000)
    at: datetime


@router.post("/api/campaigns/{campaign_id}/lots")
def schedule_campaign_lot(campaign_id: int, payload: LotIn, db: Db, user: Admin) -> dict:
    """Schedule a lot: the next guests still to go receive the email at the time given."""
    campaign = _campaign(db, campaign_id)
    try:
        lot = schedule_lot(db, campaign, user_id=user.id, size=payload.size, at=payload.at)
    except SendError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc
    _audit(db, user, "campaign.lot_scheduled", campaign, lot_id=lot.id, size=lot.size,
           scheduled_at=lot.scheduled_at.isoformat())
    db.commit()
    return _detail(db, campaign)


@router.delete("/api/campaigns/{campaign_id}/lots/{lot_id}")
def cancel_campaign_lot(campaign_id: int, lot_id: int, db: Db, user: Operator) -> dict:
    """Cancel a lot that has not started: nobody in it receives anything."""
    campaign = _campaign(db, campaign_id)
    lot = db.get(MailingSendLot, lot_id)
    if lot is None or lot.campaign_id != campaign.id:
        raise HTTPException(404, "Lote no encontrado")
    try:
        cancel_lot(db, campaign, lot)
    except SendError as exc:
        raise HTTPException(400, str(exc)) from exc
    _audit(db, user, "campaign.lot_cancelled", campaign, lot_id=lot.id, size=lot.size)
    db.commit()
    return _detail(db, campaign)


@router.get("/api/public/campaigns/assets/{name}")
def campaign_asset(name: str) -> FileResponse:
    """Letterhead and signature of the emails Brevo delivers, which link them."""
    path = PUBLIC_ASSETS.get(name)
    if path is None or not path.is_file():
        raise HTTPException(404, "No encontrado")
    return FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})


def _recipient_by_token(db: Session, token: str) -> MailingRecipient | None:
    if not token or len(token) > 64:
        return None
    return db.scalar(select(MailingRecipient).where(MailingRecipient.token == token))


@router.get("/api/public/campaigns/unsubscribe/{token}", response_class=HTMLResponse)
def unsubscribe_form(token: str, db: Db) -> HTMLResponse:
    recipient = _recipient_by_token(db, token)
    if recipient is None:
        return HTMLResponse(unsubscribe_page(FALLBACK_LANGUAGE, state="invalid"), 404)
    return HTMLResponse(unsubscribe_page(recipient.language, state="confirm", token=token))


@router.post("/api/public/campaigns/unsubscribe/{token}", response_class=HTMLResponse)
def unsubscribe_confirm(token: str, db: Db) -> HTMLResponse:
    """The confirmation form and RFC 8058 one-click unsubscribe both land here."""
    recipient = _recipient_by_token(db, token)
    if recipient is None or unsubscribe(db, token) is None:
        return HTMLResponse(unsubscribe_page(FALLBACK_LANGUAGE, state="invalid"), 404)
    db.add(AuditEvent(
        action="campaign.unsubscribed",
        detail={"campaign_id": recipient.campaign_id, "recipient_id": recipient.id},
    ))
    db.commit()
    return HTMLResponse(unsubscribe_page(recipient.language, state="done"))


def _brevo_token(request: Request) -> str:
    """The token of the request: Authorization: Bearer, or the custom X-Webhook-Token."""
    header = request.headers.get("Authorization", "")
    if header[:7].lower() == "bearer ":
        return header[7:].strip()
    return request.headers.get("X-Webhook-Token", "").strip()


@router.post("/webhooks/brevo")
async def brevo_webhook(request: Request, db: Db) -> dict:
    """Campaign events from Brevo (see app.brevo_events). Public through the VPS proxy."""
    expected = get_settings().brevo_webhook_token
    if not expected:
        raise HTTPException(503, "Webhook de Brevo no configurado")
    if not hmac.compare_digest(_brevo_token(request).encode(), expected.encode()):
        raise HTTPException(401, "Token no válido")
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 2 * 1024 * 1024:
            raise HTTPException(413, "Evento de Brevo demasiado grande")
    try:
        payload = json.loads(bytes(raw))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(400, "Evento de Brevo no válido") from exc
    result = ingest(db, payload)
    db.commit()
    return {"status": "ok", **result}
