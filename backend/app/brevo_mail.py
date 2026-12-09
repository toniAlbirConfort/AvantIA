"""Campaign emails sent through Brevo's transactional API.

AvantIA builds every email itself (app.campaigns.render); Brevo only delivers it and
reports what happened through the webhook (app.brevo_events). Each email carries the tags
``avantia`` and ``avantia-<campaign>``, plus ``avantia-test`` for test sends, which is how
the webhook recognises AvantIA's events among those of the whole Brevo account.
"""

from __future__ import annotations

import httpx

from app.config import get_settings

TEST_TAG = "avantia-test"


class BrevoMailError(RuntimeError):
    """A Brevo error safe to store and show: it never carries the API key.

    ``permanent`` errors belong to this recipient (Brevo rejected the address or the
    email); the others (network, authentication, limits) would fail for everybody.
    """

    def __init__(self, message: str, *, permanent: bool = False) -> None:
        super().__init__(message)
        self.permanent = permanent


def campaign_tags(campaign_id: int, *, test: bool = False) -> list[str]:
    tags = ["avantia", f"avantia-{campaign_id}"]
    return [*tags, TEST_TAG] if test else tags


def send_email(
    *, to: str, subject: str, html: str, text: str, sender_email: str, sender_name: str,
    reply_to: str, tags: list[str], unsubscribe_url: str | None = None,
) -> str:
    """Send one email and return Brevo's message id."""
    settings = get_settings()
    if not settings.brevo_api_key:
        raise BrevoMailError("Falta BREVO_API_KEY: no se puede enviar por Brevo")
    if not sender_email:
        raise BrevoMailError("Falta el remitente de las campañas (CAMPAIGN_FROM o SMTP_FROM)")
    payload: dict[str, object] = {
        "sender": {"email": sender_email, "name": sender_name},
        "to": [{"email": to}],
        "subject": subject,
        "htmlContent": html,
        "textContent": text,
        "tags": tags,
    }
    if reply_to:
        payload["replyTo"] = {"email": reply_to, "name": sender_name}
    if unsubscribe_url:
        # One-click unsubscribe (RFC 8058): Gmail and Yahoo ask it of bulk senders.
        payload["headers"] = {
            "List-Unsubscribe": f"<{unsubscribe_url}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        }
    try:
        response = httpx.post(
            settings.brevo_api_url,
            headers={"api-key": settings.brevo_api_key, "accept": "application/json"},
            json=payload,
            timeout=max(float(settings.brevo_timeout_seconds), 1.0),
        )
    except httpx.HTTPError as exc:
        raise BrevoMailError(f"Brevo no respondió: {type(exc).__name__}") from exc
    if response.status_code >= 400:
        try:
            detail = str(response.json().get("message") or "")[:200]
        except ValueError:
            detail = ""
        # 400: Brevo rejected this email (bad address, content...). 401/403/429/5xx: the
        # key, the plan's limits or Brevo itself, which would fail for every recipient.
        raise BrevoMailError(
            f"Brevo rechazó el envío ({response.status_code}){': ' + detail if detail else ''}",
            permanent=response.status_code == 400,
        )
    try:
        message_id = response.json().get("messageId")
    except (ValueError, AttributeError):
        message_id = None
    if not isinstance(message_id, str) or not message_id.strip():
        raise BrevoMailError("Brevo no devolvió el identificador del mensaje")
    return message_id.strip()
