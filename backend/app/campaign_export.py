"""Export a campaign to send it from Brevo.

AvantIA does not send campaigns. The export is a ZIP with what Brevo needs:

- ``contactos.csv``: the included guests, one row each, with their language and every
  personal value already written in that language (name, apartment, last stay, and up to
  three free date windows chosen for them, as in the preview).
- ``plantilla-<idioma>.html``: the email of each language in the audience, with Brevo
  merge tags (``{{ contact.NOMBRE }}``) where each guest's values go and conditionals
  that leave out the greeting name or the date rows a guest does not have.
- ``LEEME.txt``: subject and preheader per language, and the steps to follow in Brevo.

Brevo sends one campaign per language, each to the contacts whose IDIOMA matches. Brevo
manages unsubscribes with its own ``{{ unsubscribe }}`` link; addresses already on the
AvantIA suppression list are not in the export. Nothing here contacts Brevo.
"""

from __future__ import annotations

import csv
import html
import io
import zipfile
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.campaign_windows import (
    WINDOWS_PER_GUEST,
    guest_bedrooms,
    pick_windows,
    window_availability,
)
from app.campaigns import (
    CHROME,
    CONTENT_FIELDS,
    FALLBACK_LANGUAGE,
    LANGUAGE_NAMES,
    WINDOW_TEXT,
    CampaignError,
    _fill,
    _full_date,
    _last_property,
    _layout,
    _values,
    _window_rows,
    public_base,
    room_line,
    sender,
    template_style,
)
from app.models import MailingCampaign, MailingRecipient

WINDOW_COLUMNS = tuple(
    column for n in range(1, WINDOWS_PER_GUEST + 1)
    for column in (f"FECHAS_{n}", f"NOCHES_{n}", f"DETALLE_{n}")
)
COLUMNS = (
    "EMAIL", "NOMBRE", "IDIOMA", "ALOJAMIENTO", "ULTIMA_ESTANCIA", "ESTANCIAS",
    "MES_HABITUAL", "FRASE", *WINDOW_COLUMNS,
)
# Personal values of the message variables, as Brevo merge tags.
TAGS = {
    "nombre": "{{ contact.NOMBRE }}",
    "alojamiento": "{{ contact.ALOJAMIENTO }}",
    "ultima_estancia": "{{ contact.ULTIMA_ESTANCIA }}",
    "estancias": "{{ contact.ESTANCIAS }}",
    "mes_habitual": "{{ contact.MES_HABITUAL }}",
}


def _language(campaign: MailingCampaign, recipient: MailingRecipient) -> str:
    content = campaign.content or {}
    return recipient.language if recipient.language in content else FALLBACK_LANGUAGE


def contact_row(
    campaign: MailingCampaign, recipient: MailingRecipient,
    availability: dict[str, dict] | None,
) -> dict[str, str]:
    """The Brevo contact of a guest: their values written in the language they will get."""
    language = _language(campaign, recipient)
    guest = {"first_name": recipient.first_name, **(recipient.data or {})}
    values = _values(campaign, language, guest)
    chosen = pick_windows(list(campaign.windows or []), availability, guest)
    sizes = next(iter((availability or {}).values()), {}).get("bedrooms")
    fields = (campaign.content or {}).get(language, {})
    # The line for the size of their apartment, already written: the template prints it.
    line = _fill(room_line(fields, guest_bedrooms(guest, sizes)), values, set())
    rows = _window_rows(language, chosen, _last_property(guest))
    row = {
        "EMAIL": recipient.email or "",
        "NOMBRE": values["nombre"],
        "IDIOMA": language,
        "ALOJAMIENTO": values["alojamiento"],
        "ULTIMA_ESTANCIA": values["ultima_estancia"],
        "ESTANCIAS": values["estancias"],
        "MES_HABITUAL": values["mes_habitual"],
        "FRASE": line,
    }
    for n in range(1, WINDOWS_PER_GUEST + 1):
        item = rows[n - 1] if n <= len(rows) else None
        row[f"FECHAS_{n}"] = item["dates"] if item else ""
        row[f"NOCHES_{n}"] = item["nights"] if item else ""
        row[f"DETALLE_{n}"] = item["detail"] if item else ""
    return row


def template(campaign: MailingCampaign, language: str, *, today: date | None = None) -> dict:
    """Subject, preheader and HTML of one language, with Brevo merge tags."""
    content = campaign.content or {}
    if language not in content:
        raise CampaignError(f"La campaña no tiene texto en {LANGUAGE_NAMES[language].lower()}")
    fields = content[language]
    values = {**_values(campaign, language, {}), **TAGS}
    unknown: set[str] = set()
    parts = {field: _fill(fields.get(field, ""), values, unknown) for field in CONTENT_FIELDS}
    with_name, without_name = CHROME[language]["greeting"]
    parts.update(
        greeting=without_name,
        greeting_html=(
            "{% if contact.NOMBRE %}"
            + html.escape(with_name.format(name="\0")).replace("\0", TAGS["nombre"])
            + "{% else %}" + html.escape(without_name) + "{% endif %}"
        ),
        code=values["codigo"],
        valid_until=values["valida_hasta"],
        cta_url=(campaign.offer or {}).get("cta_url") or "",
        windows=[
            {
                "dates": f"{{{{ contact.FECHAS_{n} }}}}",
                "nights": f"{{{{ contact.NOCHES_{n} }}}}",
                "detail": f"{{{{ contact.DETALLE_{n} }}}}",
                # The first row always exists: the whole block depends on it.
                "open": "" if n == 1 else f"{{% if contact.FECHAS_{n} %}}",
                "close": "" if n == 1 else "{% endif %}",
            }
            for n in range(1, WINDOWS_PER_GUEST + 1)
        ] if campaign.windows else [],
        room_line="{{ contact.FRASE }}",
        room_line_open="{% if contact.FRASE %}",
        room_line_close="{% endif %}",
        windows_open="{% if contact.FECHAS_1 %}",
        windows_close="{% endif %}",
        windows_note=WINDOW_TEXT[language]["note"].format(
            date=_full_date(language, (today or date.today()).isoformat())
        ),
    )
    return {
        "subject": parts["subject"],
        "preheader": parts["preheader"],
        "html": _layout(
            language, parts, "{{ unsubscribe }}", hosted_images=True,
            style=template_style(campaign.template),
        ),
        "unknown": sorted(unknown),
    }


def _csv(rows: list[dict[str, str]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=COLUMNS, delimiter=";", lineterminator="\r\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def _readme(
    campaign: MailingCampaign, counts: dict[str, int], templates: dict[str, dict],
    excluded: int, without_dates: int, today: date,
) -> str:
    lines = [
        f"Campaña: {campaign.name}",
        f"Exportada el {today.strftime('%d/%m/%Y')} desde AvantIA. Remitente: {sender()}",
        f"Destinatarios: {sum(counts.values())} (excluidos: {excluded}).",
        "",
        "La disponibilidad de las fechas es la de hoy. Si pasan días antes del envío,",
        "vuelve a exportar para que cada cliente reciba fechas que sigan libres.",
    ]
    if not public_base().startswith("https://"):
        lines.append(
            f"Atención: las imágenes de cabecera y firma se enlazan desde {public_base()}, "
            "que no es una dirección pública https. Súbelas a Brevo y cambia su enlace "
            "en la plantilla, o no se verán."
        )
    if without_dates:
        lines.append(
            f"{without_dates} destinatarios no tienen ninguna fecha libre que ofrecerles: "
            "su email sale sin el bloque de fechas."
        )
    lines += [
        "",
        "PASOS EN BREVO",
        "1. Contactos › Importar contactos › Subir un archivo: elige contactos.csv",
        "   (separador «;», UTF-8). Crea una lista nueva para esta campaña.",
        "2. Asocia cada columna a un atributo de contacto. Crea como texto los que no",
        "   existan: " + ", ".join(column for column in COLUMNS if column != "EMAIL") + ".",
        "3. Por cada idioma de la tabla, crea una campaña de email:",
        "   - Destinatarios: la lista nueva, filtrada por IDIOMA igual al código del idioma.",
        "   - Diseño: «Pegar tu código» con el HTML de plantilla-<código>.html.",
        "   - Asunto y texto de vista previa: los de la tabla.",
        f"   - Etiqueta (Configuración › Etiqueta): avantia-{campaign.id}. Con ella AvantIA",
        "     recibe las entregas, aperturas, clics, bajas y rebotes de esta campaña.",
        "4. Envía una prueba a una dirección interna y revisa nombres, fechas e imágenes",
        "   antes de programar el envío.",
        "",
        "Las bajas las gestiona Brevo con su propio enlace y llegan a AvantIA por el",
        "webhook. Las direcciones dadas de baja, con quejas de spam o rebotes duros no",
        "están en el archivo.",
        "",
        "IDIOMAS",
    ]
    for language, count in sorted(counts.items()):
        item = templates[language]
        lines += [
            "",
            f"{language} · {LANGUAGE_NAMES[language]} · {count} destinatarios",
            f"  Asunto: {item['subject']}",
            f"  Vista previa: {item['preheader']}",
        ]
        if item["unknown"]:
            lines.append("  Aviso: variables desconocidas: " + ", ".join(
                f"{{{name}}}" for name in item["unknown"]
            ))
    return "\r\n".join(lines) + "\r\n"


def export_brevo(
    db: Session, campaign: MailingCampaign, *, today: date | None = None
) -> tuple[bytes, dict]:
    """The ZIP for Brevo and a summary for the audit log."""
    today = today or date.today()
    if not campaign.windows:
        raise CampaignError("La campaña no ofrece fechas: añádelas en «Fechas libres»")
    recipients = list(db.scalars(
        select(MailingRecipient)
        .where(MailingRecipient.campaign_id == campaign.id, MailingRecipient.status == "included")
        .order_by(MailingRecipient.id)
    ))
    if not recipients:
        raise CampaignError("La campaña no tiene destinatarios incluidos")
    excluded = db.scalar(
        select(func.count()).select_from(MailingRecipient).where(
            MailingRecipient.campaign_id == campaign.id, MailingRecipient.status != "included"
        )
    ) or 0
    availability = window_availability(db, list(campaign.windows or []))
    rows = [contact_row(campaign, recipient, availability) for recipient in recipients]
    without_dates = sum(1 for row in rows if not row["FECHAS_1"])
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["IDIOMA"]] = counts.get(row["IDIOMA"], 0) + 1
    templates = {language: template(campaign, language, today=today) for language in counts}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("contactos.csv", _csv(rows))
        for language, item in templates.items():
            archive.writestr(f"plantilla-{language}.html", item["html"])
        archive.writestr(
            "LEEME.txt", _readme(campaign, counts, templates, excluded, without_dates, today)
        )
    return buffer.getvalue(), {
        "recipients": len(rows), "languages": counts, "without_dates": without_dates,
    }
