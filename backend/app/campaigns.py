"""Win-back email campaigns built on the "Clientes a recuperar" list.

A campaign keeps the retention filters the operator chose, freezes the audience those
filters give (who is included and why the rest is left out) and holds the message in
each language. Emails are laid out here, so the operator sees exactly what each guest
would receive. Nothing is sent from this module: delivery comes in a later phase.

Campaigns offer availability, not discounts: each email lists the free date windows
that suit the guest best (see app/campaign_windows.py). The discount box only shows
when the operator fills it in.

Every guest linked to one customer card with their own email address is included,
whatever the Avantio "Newsletters" flag says (``email_opt_in``, kept in each
recipient's data): the business counts them all as reachable. Every email carries an
unsubscribe link, and addresses on the suppression list are never included, whatever
Avantio says later. A guest whose name, or any customer card linked to them, carries the
Avantio "(NO USAR)" mark is never included either. Each email recalls the guest's last
stay: its month and its apartment.
"""

from __future__ import annotations

import html
import re
import secrets
from datetime import UTC, date, datetime
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import campaign_windows
from app.analytics import SOLD_STATUSES
from app.campaign_windows import guest_bedrooms, pick_windows
from app.config import get_settings
from app.customers import fold, is_ota_email
from app.models import Customer, MailingCampaign, MailingRecipient, MailingSuppression
from app.retention import retention_view

LANGUAGES = ("es", "en", "fr", "de", "nl", "nb")
LANGUAGE_NAMES = {
    "es": "Español", "en": "Inglés", "fr": "Francés", "de": "Alemán", "nl": "Neerlandés",
    "nb": "Noruego",
}
FALLBACK_LANGUAGE = "en"
# Avantio exports the customer language as a name or a code; both are accepted.
LANGUAGE_ALIASES = {
    "es": ("es", "spa", "espanol", "castellano", "spanish", "espagnol", "spanisch", "spaans",
           "catalan", "catala", "valenciano", "valencia", "ca", "gl", "eu"),
    "en": ("en", "eng", "ingles", "english", "anglais", "englisch", "engels", "engelsk"),
    "fr": ("fr", "fra", "fre", "frances", "french", "francais", "franzosisch", "frans"),
    "de": ("de", "deu", "ger", "aleman", "german", "deutsch", "allemand", "duits", "tysk"),
    "nl": ("nl", "nld", "dut", "neerlandes", "holandes", "dutch", "nederlands", "flamenco",
           "vlaams", "flemish", "neerlandais"),
    "nb": ("nb", "no", "nn", "nor", "noruego", "norwegian", "norsk", "bokmal", "norvegien"),
}
_ALIAS = {alias: code for code, aliases in LANGUAGE_ALIASES.items() for alias in aliases}

EXCLUSION_REASONS = {
    "do_not_use": "Marcado NO USAR",
    "no_match": "Sin ficha de cliente",
    "ambiguous": "Varias fichas con ese nombre",
    "no_email": "Sin email",
    "ota_email": "Email de portal (Booking, Airbnb…)",
    "suppressed": "Baja, spam o rebote",
    "duplicate_email": "Email repetido en la campaña",
    "manual": "Excluido por el operador",
}
VARIABLES = {
    "nombre": "Nombre del huésped (vacío si no consta)",
    "ultima_estancia": "Mes y año de la última estancia",
    "estancias": "Número de estancias",
    "mes_habitual": "Meses en que suele venir",
    "codigo": "Código de la oferta (opcional)",
    "valida_hasta": "Fecha límite de la oferta (opcional)",
}
FILTER_KEYS = (
    "target_year", "base_years", "min_stays", "channel", "contact", "q", "month_from",
    "month_to",
)
# The badge is optional: a short line in a yellow label above the headline. Each guest
# also gets, under the message, the line for the size of the apartment of their last stay
# (line_1, line_2, line_3: bedrooms); a size without a line, or unknown, adds nothing.
ROOM_LINES = {1: "line_1", 2: "line_2", 3: "line_3"}
CONTENT_FIELDS = (
    "subject", "preheader", "badge", "headline", "body", *ROOM_LINES.values(), "offer",
    "cta_label",
)
CONTENT_LIMITS = {
    "subject": 150, "preheader": 200, "headline": 120, "body": 5000, "offer": 200,
    "cta_label": 60, "badge": 60, **{field: 300 for field in ROOM_LINES.values()},
}

MONTHS = {
    "es": ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
           "septiembre", "octubre", "noviembre", "diciembre"],
    "en": ["January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December"],
    "fr": ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
           "septembre", "octobre", "novembre", "décembre"],
    "de": ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
           "September", "Oktober", "November", "Dezember"],
    "nl": ["januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus",
           "september", "oktober", "november", "december"],
    "nb": ["januar", "februar", "mars", "april", "mai", "juni", "juli", "august",
           "september", "oktober", "november", "desember"],
}
MONTH_YEAR = {
    "es": "{month} de {year}", "en": "{month} {year}", "fr": "{month} {year}",
    "de": "{month} {year}", "nl": "{month} {year}", "nb": "{month} {year}",
}
FULL_DATE = {
    "es": "{day} de {month} de {year}", "en": "{day} {month} {year}",
    "fr": "{day} {month} {year}", "de": "{day}. {month} {year}", "nl": "{day} {month} {year}",
    "nb": "{day}. {month} {year}",
}
# Fixed pieces of the layout; the operator edits the message, not these.
CHROME = {
    "es": {
        "greeting": ("Hola, {name}:", "Hola:"),
        "property": "nuestros apartamentos",
        "offer_title": "Tu ventaja exclusiva",
        "code": "Código",
        "valid_until": "Válido para reservas hechas hasta el {date}.",
        "signature": "Un saludo,\nEl equipo de {company}",
        "reason": "Recibes este correo porque te alojaste con nosotros. Si no quieres recibir "
                  "más ofertas, puedes darte de baja cuando quieras.",
        "unsubscribe": "Darme de baja",
        "unsubscribe_question": "¿Quieres dejar de recibir nuestras ofertas por email?",
        "unsubscribe_button": "Confirmar la baja",
        "unsubscribe_done": "Listo. No volverás a recibir ofertas por email de {company}.",
        "invalid": "Este enlace no es válido o ha caducado.",
    },
    "en": {
        "greeting": ("Dear {name},", "Hello,"),
        "property": "our apartments",
        "offer_title": "Your exclusive offer",
        "code": "Code",
        "valid_until": "Valid for bookings made until {date}.",
        "signature": "Kind regards,\nThe {company} team",
        "reason": "You are receiving this email because you stayed with us. If you would "
                  "rather not receive our offers, you can unsubscribe at any time.",
        "unsubscribe": "Unsubscribe",
        "unsubscribe_question": "Would you like to stop receiving our offers by email?",
        "unsubscribe_button": "Confirm unsubscribe",
        "unsubscribe_done": "Done. You will no longer receive offers by email from {company}.",
        "invalid": "This link is not valid or has expired.",
    },
    "fr": {
        "greeting": ("Bonjour {name},", "Bonjour,"),
        "property": "nos appartements",
        "offer_title": "Votre avantage exclusif",
        "code": "Code",
        "valid_until": "Valable pour les réservations effectuées jusqu’au {date}.",
        "signature": "Bien cordialement,\nL’équipe {company}",
        "reason": "Vous recevez cet e-mail car vous avez séjourné chez nous. Si vous ne "
                  "souhaitez plus recevoir nos offres, vous pouvez vous désabonner à tout "
                  "moment.",
        "unsubscribe": "Se désabonner",
        "unsubscribe_question": "Vous ne souhaitez plus recevoir nos offres par e-mail ?",
        "unsubscribe_button": "Confirmer le désabonnement",
        "unsubscribe_done": "C’est fait. Vous ne recevrez plus nos offres par e-mail "
                            "({company}).",
        "invalid": "Ce lien n’est pas valide ou a expiré.",
    },
    "de": {
        "greeting": ("Hallo {name},", "Guten Tag,"),
        "property": "unseren Apartments",
        "offer_title": "Ihr exklusiver Vorteil",
        "code": "Code",
        "valid_until": "Gültig für Buchungen bis zum {date}.",
        "signature": "Herzliche Grüße\nIhr Team von {company}",
        "reason": "Sie erhalten diese E-Mail, weil Sie bei uns zu Gast waren. Wenn Sie keine "
                  "Angebote mehr erhalten möchten, können Sie sich jederzeit abmelden.",
        "unsubscribe": "Abmelden",
        "unsubscribe_question": "Möchten Sie unsere Angebote nicht mehr per E-Mail erhalten?",
        "unsubscribe_button": "Abmeldung bestätigen",
        "unsubscribe_done": "Erledigt. Sie erhalten von {company} keine Angebote mehr per "
                            "E-Mail.",
        "invalid": "Dieser Link ist ungültig oder abgelaufen.",
    },
    "nl": {
        "greeting": ("Beste {name},", "Beste gast,"),
        "property": "onze appartementen",
        "offer_title": "Uw exclusieve voordeel",
        "code": "Code",
        "valid_until": "Geldig voor boekingen tot en met {date}.",
        "signature": "Met vriendelijke groet,\nHet team van {company}",
        "reason": "U ontvangt deze e-mail omdat u bij ons heeft verbleven. Wilt u geen "
                  "aanbiedingen meer ontvangen, dan kunt u zich op elk moment afmelden.",
        "unsubscribe": "Afmelden",
        "unsubscribe_question": "Wilt u onze aanbiedingen niet meer per e-mail ontvangen?",
        "unsubscribe_button": "Afmelding bevestigen",
        "unsubscribe_done": "Gelukt. U ontvangt geen aanbiedingen meer per e-mail van "
                            "{company}.",
        "invalid": "Deze link is ongeldig of verlopen.",
    },
    "nb": {
        "greeting": ("Hei {name},", "Hei,"),
        "property": "leilighetene våre",
        "offer_title": "Din eksklusive fordel",
        "code": "Kode",
        "valid_until": "Gjelder for bestillinger gjort innen {date}.",
        "signature": "Vennlig hilsen\n{company}",
        "reason": "Du får denne e-posten fordi du har bodd hos oss. Vil du ikke lenger motta "
                  "tilbud, kan du når som helst melde deg av.",
        "unsubscribe": "Meld deg av",
        "unsubscribe_question": "Vil du slutte å motta tilbudene våre på e-post?",
        "unsubscribe_button": "Bekreft avmelding",
        "unsubscribe_done": "Ferdig. Du får ikke lenger tilbud på e-post fra {company}.",
        "invalid": "Denne lenken er ugyldig eller utløpt.",
    },
}
DEFAULT_CONTENT = {
    "es": {
        "subject": "Albir te espera: aún quedan fechas libres para ti",
        "preheader": "Hemos mirado las fechas que suelen encajar contigo y todavía hay sitio.",
        "headline": "¿Volvemos a verte en Albir?",
        "body": "Nos encantó recibirte en nuestros apartamentos en {ultima_estancia} y nos haría "
                "mucha ilusión volver a verte.\n\n"
                "Hemos revisado nuestro calendario y todavía quedan fechas libres que pueden "
                "encajar con tus vacaciones. Te dejamos abajo las que mejor te pueden venir.\n\n"
                "Si te interesa alguna, o prefieres otras fechas, responde a este correo y te "
                "atenderemos personalmente.",
        "offer": "",
        "cta_label": "Ver disponibilidad",
    },
    "en": {
        "subject": "Albir is waiting: there are still free dates for you",
        "preheader": "We have checked the dates that usually suit you, and there is still room.",
        "headline": "Shall we see you again in Albir?",
        "body": "We loved having you in our apartments in {ultima_estancia}, and it would be "
                "wonderful to welcome you back.\n\n"
                "We have checked our calendar and there are still free dates that may suit "
                "your holidays. You will find the best ones for you below.\n\n"
                "If any of them interests you, or you would prefer other dates, simply reply "
                "to this email and we will look after you personally.",
        "offer": "",
        "cta_label": "Check availability",
    },
    "fr": {
        "subject": "Albir vous attend : il reste des dates libres pour vous",
        "preheader": "Nous avons regardé les dates qui vous conviennent d’habitude : il reste "
                     "de la place.",
        "headline": "Et si nous vous revoyions à Albir ?",
        "body": "Nous avons été ravis de vous accueillir dans nos appartements en "
                "{ultima_estancia} et serions heureux de vous recevoir à nouveau.\n\n"
                "Nous avons consulté notre calendrier et il reste des dates libres qui "
                "pourraient correspondre à vos vacances. Vous trouverez ci-dessous celles qui "
                "vous conviendraient le mieux.\n\n"
                "Si l’une d’elles vous intéresse, ou si vous préférez d’autres dates, répondez "
                "simplement à cet e-mail : nous nous occuperons de vous personnellement.",
        "offer": "",
        "cta_label": "Voir les disponibilités",
    },
    "de": {
        "subject": "Albir wartet auf Sie: Es gibt noch freie Termine",
        "preheader": "Wir haben die Termine geprüft, die Ihnen sonst gut passen – es ist "
                     "noch Platz.",
        "headline": "Sehen wir uns wieder in Albir?",
        "body": "Es war uns eine Freude, Sie im {ultima_estancia} in unseren Apartments zu Gast "
                "zu haben, und wir würden Sie gerne wieder begrüßen.\n\n"
                "Wir haben in unseren Kalender geschaut: Es gibt noch freie Termine, die zu "
                "Ihrem Urlaub passen könnten. Unten finden Sie die, die am besten zu Ihnen "
                "passen.\n\n"
                "Wenn Sie einer davon interessiert oder Sie lieber andere Termine möchten, "
                "antworten Sie einfach auf diese E-Mail. Wir kümmern uns persönlich um Sie.",
        "offer": "",
        "cta_label": "Verfügbarkeit prüfen",
    },
    "nl": {
        "subject": "Albir wacht op u: er zijn nog vrije data",
        "preheader": "We hebben gekeken naar de data die u meestal goed uitkomen, en er is "
                     "nog plaats.",
        "headline": "Zien we u terug in Albir?",
        "body": "Wat fijn dat u in {ultima_estancia} in onze appartementen verbleef. We "
                "zouden u graag opnieuw verwelkomen.\n\n"
                "We hebben onze agenda bekeken en er zijn nog vrije data die bij uw vakantie "
                "kunnen passen. Hieronder vindt u de data die u het best uitkomen.\n\n"
                "Spreekt een ervan u aan, of heeft u liever andere data? Beantwoord dan "
                "gewoon deze e-mail; we helpen u graag persoonlijk.",
        "offer": "",
        "cta_label": "Beschikbaarheid bekijken",
    },
    "nb": {
        "subject": "Albir venter på deg: det er fortsatt ledige datoer",
        "preheader": "Vi har sjekket datoene som pleier å passe deg, og det er fortsatt plass.",
        "headline": "Ses vi igjen i Albir?",
        "body": "Det var en glede å ha deg i leilighetene våre i {ultima_estancia}, og vi "
                "vil gjerne ønske deg velkommen tilbake.\n\n"
                "Vi har sjekket kalenderen vår, og det er fortsatt ledige datoer som kan passe "
                "ferien din. Nedenfor finner du de som passer deg best.\n\n"
                "Er noen av dem interessante, eller vil du heller ha andre datoer? Svar på "
                "denne e-posten, så hjelper vi deg personlig.",
        "offer": "",
        "cta_label": "Se ledighet",
    },
}
# Short-break offer: sold as a new way to come, never as a cut minimum or a price. The
# family line names the 3-bedroom apartments, the ones with room to spare this winter.
ESCAPE_CONTENT = {
    "es": {
        "subject": "Este invierno, Albir también en escapada ☀️",
        "preheader": "Ahora puedes reservar desde 3 noches: un puente, un fin de semana largo "
                     "o unos días de sol.",
        "badge": "☀️ Albir se disfruta al 100 %",
        "headline": "Un poco de Albir, cuando te apetezca",
        "body": "Nos encantó recibirte en nuestros apartamentos en {ultima_estancia}. Como ya nos "
                "conoces, queremos que seas de los primeros en saberlo: este invierno puedes "
                "volver a Albir en formato escapada, desde 3 noches.",
        "offer": "Escapadas desde 3 noches, para estancias hasta el 31 de enero",
        "cta_label": "Reservar mi escapada",
    },
    "en": {
        "subject": "This winter, Albir comes as a short break too ☀️",
        "preheader": "You can now book from 3 nights: a long weekend or a few days of winter "
                     "sun.",
        "badge": "☀️ Albir, always 100% enjoyable",
        "headline": "A little Albir, whenever you fancy it",
        "body": "We loved having you in our apartments in {ultima_estancia}. As you already "
                "know us, we wanted you to be among the first to hear: this winter you can "
                "come back to Albir for a short break, from 3 nights.",
        "offer": "Short breaks from 3 nights, for stays until 31 January",
        "cta_label": "Book my short break",
    },
    "fr": {
        "subject": "Cet hiver, Albir aussi en court séjour ☀️",
        "preheader": "Vous pouvez désormais réserver à partir de 3 nuits : un long week-end "
                     "ou quelques jours de soleil.",
        "badge": "☀️ Albir, un plaisir à 100 %",
        "headline": "Un peu d’Albir, quand vous en avez envie",
        "body": "Nous avons été ravis de vous accueillir dans nos appartements en "
                "{ultima_estancia}. Comme vous nous connaissez déjà, nous tenions à ce que vous "
                "soyez parmi les "
                "premiers informés : cet hiver, vous pouvez revenir à Albir pour un court "
                "séjour, à partir de 3 nuits.",
        "offer": "Courts séjours à partir de 3 nuits, jusqu’au 31 janvier",
        "cta_label": "Réserver mon court séjour",
    },
    "de": {
        "subject": "Diesen Winter: Albir auch als Kurzurlaub ☀️",
        "preheader": "Ab sofort buchbar ab 3 Nächten: ein langes Wochenende oder ein paar "
                     "Tage Wintersonne.",
        "badge": "☀️ Albir – immer 100 % Genuss",
        "headline": "Ein bisschen Albir, wann immer Sie möchten",
        "body": "Es war uns eine Freude, Sie im {ultima_estancia} in unseren Apartments zu Gast "
                "zu haben. Weil Sie uns schon kennen, sollen Sie es als Erste erfahren: "
                "Diesen Winter können Sie Albir auch als Kurzurlaub genießen, ab 3 "
                "Nächten.",
        "offer": "Kurzurlaub ab 3 Nächten, für Aufenthalte bis zum 31. Januar",
        "cta_label": "Kurzurlaub buchen",
    },
    "nl": {
        "subject": "Deze winter kan Albir ook als korte break ☀️",
        "preheader": "U kunt nu boeken vanaf 3 nachten: een lang weekend of een paar dagen "
                     "winterzon.",
        "badge": "☀️ Albir, altijd 100 % genieten",
        "headline": "Een beetje Albir, wanneer het u uitkomt",
        "body": "Wat fijn dat u in {ultima_estancia} in onze appartementen verbleef. Omdat "
                "u ons al kent, willen we dat u het als een van de eersten hoort: deze winter "
                "kunt u voor een korte break naar Albir terugkomen, vanaf 3 nachten.",
        "offer": "Korte breaks vanaf 3 nachten, voor verblijven tot en met 31 januari",
        "cta_label": "Mijn korte break boeken",
    },
    "nb": {
        "subject": "Denne vinteren kan du også ta en kortferie i Albir ☀️",
        "preheader": "Nå kan du bestille fra 3 netter: en langhelg eller noen dager med "
                     "vintersol.",
        "badge": "☀️ Albir, alltid 100 % nytelse",
        "headline": "Litt Albir, når det passer deg",
        "body": "Det var en glede å ha deg i leilighetene våre i {ultima_estancia}. Siden "
                "du allerede kjenner oss, vil vi at du skal være blant de første som får "
                "vite det: denne vinteren kan du komme tilbake til Albir på kortferie, fra "
                "3 netter.",
        "offer": "Kortferie fra 3 netter, for opphold frem til 31. januar",
        "cta_label": "Bestill kortferien min",
    },
}
# The same short-break offer, told as winter sun and time off, for the postcard layout.
ESCAPE_POSTCARD_CONTENT = {
    "es": {
        "subject": "¿Te escapas al sol de Albir este invierno? ☀️",
        "preheader": "Escapadas desde 3 noches: un paseo por la playa, una comida al sol y unos "
                     "días para desconectar.",
        "badge": "☀️ Escapada · desde 3 noches",
        "headline": "El invierno se lleva mejor con sol",
        "body": "Seguro que aún te acuerdas de tu estancia con nosotros en {ultima_estancia}. "
                "Este invierno puedes volver unos días: un paseo por la playa, una comida al sol y "
                "desconectar sin prisas, desde 3 noches.",
        "offer": "Escapadas de invierno desde 3 noches, hasta el 31 de enero",
        "cta_label": "Elegir mis fechas",
    },
    "en": {
        "subject": "Fancy some Albir sunshine this winter? ☀️",
        "preheader": "Short breaks from 3 nights: a walk on the beach, lunch in the sun and a "
                     "few days to unwind.",
        "badge": "☀️ Short break · from 3 nights",
        "headline": "Winter is better with sunshine",
        "body": "We are sure you still remember your stay with us in {ultima_estancia}. "
                "This winter you can come back for a few days: a walk on the beach, lunch in the "
                "sun and "
                "time to unwind at your own pace, from 3 nights.",
        "offer": "Winter short breaks from 3 nights, until 31 January",
        "cta_label": "Choose my dates",
    },
    "fr": {
        "subject": "Un peu de soleil à Albir cet hiver ? ☀️",
        "preheader": "Courts séjours à partir de 3 nuits : une balade sur la plage, un déjeuner "
                     "au soleil et quelques jours pour décompresser.",
        "badge": "☀️ Court séjour · dès 3 nuits",
        "headline": "L’hiver se vit mieux au soleil",
        "body": "Vous vous souvenez sûrement de votre séjour chez nous en {ultima_estancia}. "
                "Cet hiver, vous pouvez revenir quelques jours : une balade sur la plage, un "
                "déjeuner au "
                "soleil et le temps de décompresser sans vous presser, à partir de 3 nuits.",
        "offer": "Courts séjours d’hiver à partir de 3 nuits, jusqu’au 31 janvier",
        "cta_label": "Choisir mes dates",
    },
    "de": {
        "subject": "Lust auf Wintersonne in Albir? ☀️",
        "preheader": "Kurzurlaub ab 3 Nächten: ein Spaziergang am Strand, ein Mittagessen in "
                     "der Sonne und ein paar Tage zum Abschalten.",
        "badge": "☀️ Kurzurlaub · ab 3 Nächten",
        "headline": "Mit Sonne ist der Winter schöner",
        "body": "Sicher erinnern Sie sich noch an Ihren Aufenthalt bei uns im "
                "{ultima_estancia}. Diesen Winter können Sie für ein paar Tage zurückkommen: ein "
                "Spaziergang am Strand, "
                "ein Mittagessen in der Sonne und in aller Ruhe abschalten, ab 3 Nächten.",
        "offer": "Winter-Kurzurlaub ab 3 Nächten, bis zum 31. Januar",
        "cta_label": "Meine Termine wählen",
    },
    "nl": {
        "subject": "Zin in wat zon in Albir deze winter? ☀️",
        "preheader": "Korte breaks vanaf 3 nachten: een strandwandeling, lunchen in de zon en "
                     "een paar dagen ontspannen.",
        "badge": "☀️ Korte break · vanaf 3 nachten",
        "headline": "De winter is fijner met zon",
        "body": "U herinnert zich vast nog uw verblijf bij ons in {ultima_estancia}. "
                "Deze winter kunt u een paar dagen terugkomen: een wandeling over het strand, "
                "lunchen in de zon "
                "en rustig ontspannen, vanaf 3 nachten.",
        "offer": "Winterbreaks vanaf 3 nachten, tot en met 31 januari",
        "cta_label": "Mijn data kiezen",
    },
    "nb": {
        "subject": "Lyst på litt sol i Albir i vinter? ☀️",
        "preheader": "Kortferie fra 3 netter: en tur på stranden, lunsj i solen og noen dager "
                     "med ro.",
        "badge": "☀️ Kortferie · fra 3 netter",
        "headline": "Vinteren er bedre med sol",
        "body": "Du husker sikkert oppholdet hos oss i {ultima_estancia}. I vinter kan du komme "
                "tilbake noen dager: en tur langs stranden, lunsj i solen og tid til å senke "
                "skuldrene, fra 3 netter.",
        "offer": "Vinterkortferie fra 3 netter, frem til 31. januar",
        "cta_label": "Velg mine datoer",
    },
}
# The line each guest gets for the size of the apartment of their last stay.
ROOM_LINE_CONTENT = {
    "es": {
        "line_1": "✨ Tu rincón en Albir te espera para unos días sin prisas.",
        "line_2": "🏡 Nuestros apartamentos de 2 dormitorios te esperan, con espacio para venir "
                  "con quien quieras.",
        "line_3": "🏡 Nuestros apartamentos de 3 dormitorios te esperan, con sitio para toda la "
                  "familia.",
    },
    "en": {
        "line_1": "✨ Your little corner of Albir is waiting for a few unhurried days.",
        "line_2": "🏡 Our 2-bedroom apartments are waiting for you, with room to come with whoever "
                  "you like.",
        "line_3": "🏡 Our 3-bedroom apartments are waiting for you, with room for the whole "
                  "family.",
    },
    "fr": {
        "line_1": "✨ Votre petit coin d’Albir vous attend pour quelques jours sans vous presser.",
        "line_2": "🏡 Nos appartements de 2 chambres vous attendent, avec de la place pour venir "
                  "avec qui vous voulez.",
        "line_3": "🏡 Nos appartements de 3 chambres vous attendent, avec de la place pour toute "
                  "la famille.",
    },
    "de": {
        "line_1": "✨ Ihr kleines Stück Albir wartet auf ein paar entspannte Tage.",
        "line_2": "🏡 Unsere Apartments mit 2 Schlafzimmern warten auf Sie – mit Platz für alle, "
                  "die Sie mitbringen möchten.",
        "line_3": "🏡 Unsere Apartments mit 3 Schlafzimmern warten auf Sie – mit Platz für die "
                  "ganze Familie.",
    },
    "nl": {
        "line_1": "✨ Uw eigen plekje in Albir wacht op u voor een paar ontspannen dagen.",
        "line_2": "🏡 Onze appartementen met 2 slaapkamers wachten op u, met plek voor wie u maar "
                  "wilt meenemen.",
        "line_3": "🏡 Onze appartementen met 3 slaapkamers wachten op u, met plek voor het hele "
                  "gezin.",
    },
    "nb": {
        "line_1": "✨ Din lille plass i Albir venter på noen rolige dager.",
        "line_2": "🏡 Leilighetene våre med 2 soverom venter på deg, med plass til dem du vil ta "
                  "med.",
        "line_3": "🏡 Leilighetene våre med 3 soverom venter på deg, med plass til hele familien.",
    },
}
for _content in (ESCAPE_CONTENT, ESCAPE_POSTCARD_CONTENT):
    for _language, _fields in _content.items():
        _fields.update(ROOM_LINE_CONTENT[_language])
for _fields in DEFAULT_CONTENT.values():
    _fields.setdefault("badge", "")
    for _field in ROOM_LINES.values():
        _fields.setdefault(_field, "")
# Each template brings its texts and the look of the email (see STYLES).
TEMPLATES = {
    "recovery": {"label": "Recuperación", "content": DEFAULT_CONTENT, "style": "classic"},
    "escape": {"label": "Escapada", "content": ESCAPE_CONTENT, "style": "classic"},
    "escape_postcard": {
        "label": "Escapada · Postal", "content": ESCAPE_POSTCARD_CONTENT, "style": "postcard",
    },
}
DEFAULT_TEMPLATE = "recovery"
# Templates that sell short breaks: their campaigns are named and dated as escapadas.
ESCAPE_TEMPLATES = ("escape", "escape_postcard")


def template_style(code: str | None) -> str:
    return TEMPLATES.get(code or DEFAULT_TEMPLATE, TEMPLATES[DEFAULT_TEMPLATE])["style"]
# Fixed pieces of the free-dates block, per language.
WINDOW_TEXT = {
    "es": {
        "title": "Fechas libres para ti",
        "own_free": "{property} está libre",
        "others_free": "Apartamentos disponibles en Albir",
        "type_free": ("Apartamentos de 1 dormitorio disponibles en Albir",
                      "Apartamentos de {n} dormitorios disponibles en Albir"),
        "nights": ("{n} noche", "{n} noches"),
        "range_same_month": "Del {d1} al {d2} de {month} de {year}",
        "range_same_year": "Del {d1} de {m1} al {d2} de {m2} de {year}",
        "note": "Disponibilidad a {date}. Puede cambiar, así que si alguna fecha te interesa, "
                "responde a este correo y te ayudamos a reservarla.",
        "and": "y",
    },
    "en": {
        "title": "Free dates for you",
        "own_free": "{property} is available",
        "others_free": "Apartments available in Albir",
        "type_free": ("1-bedroom apartments available in Albir",
                      "{n}-bedroom apartments available in Albir"),
        "nights": ("{n} night", "{n} nights"),
        "range_same_month": "{d1}–{d2} {month} {year}",
        "range_same_year": "{d1} {m1} – {d2} {m2} {year}",
        "note": "Availability as of {date}. It may change, so if any of these dates suits "
                "you, reply to this email and we will help you book it.",
        "and": "and",
    },
    "fr": {
        "title": "Des dates libres pour vous",
        "own_free": "{property} est disponible",
        "others_free": "Appartements disponibles à Albir",
        "type_free": ("Appartements avec 1 chambre disponibles à Albir",
                      "Appartements avec {n} chambres disponibles à Albir"),
        "nights": ("{n} nuit", "{n} nuits"),
        "range_same_month": "Du {d1} au {d2} {month} {year}",
        "range_same_year": "Du {d1} {m1} au {d2} {m2} {year}",
        "note": "Disponibilités au {date}. Elles peuvent évoluer : si l’une de ces dates vous "
                "intéresse, répondez à cet e-mail et nous vous aiderons à réserver.",
        "and": "et",
    },
    "de": {
        "title": "Freie Termine für Sie",
        "own_free": "{property} ist frei",
        "others_free": "Freie Apartments in Albir",
        "type_free": ("Freie Apartments mit 1 Schlafzimmer in Albir",
                      "Freie Apartments mit {n} Schlafzimmern in Albir"),
        "nights": ("{n} Nacht", "{n} Nächte"),
        "range_same_month": "{d1}.–{d2}. {month} {year}",
        "range_same_year": "{d1}. {m1} – {d2}. {m2} {year}",
        "note": "Verfügbarkeit Stand {date}. Sie kann sich ändern – wenn Ihnen ein Termin "
                "zusagt, antworten Sie einfach auf diese E-Mail und wir helfen Ihnen bei der "
                "Buchung.",
        "and": "und",
    },
    "nl": {
        "title": "Vrije data voor u",
        "own_free": "{property} is beschikbaar",
        "others_free": "Appartementen beschikbaar in Albir",
        "type_free": ("Appartementen met 1 slaapkamer beschikbaar in Albir",
                      "Appartementen met {n} slaapkamers beschikbaar in Albir"),
        "nights": ("{n} nacht", "{n} nachten"),
        "range_same_month": "{d1}–{d2} {month} {year}",
        "range_same_year": "{d1} {m1} – {d2} {m2} {year}",
        "note": "Beschikbaarheid op {date}. Dit kan veranderen; spreekt een van deze data u "
                "aan, beantwoord dan deze e-mail en we helpen u met boeken.",
        "and": "en",
    },
    "nb": {
        "title": "Ledige datoer for deg",
        "own_free": "{property} er ledig",
        "others_free": "Ledige leiligheter i Albir",
        "type_free": ("Ledige leiligheter med 1 soverom i Albir",
                      "Ledige leiligheter med {n} soverom i Albir"),
        "nights": ("{n} natt", "{n} netter"),
        "range_same_month": "{d1}.–{d2}. {month} {year}",
        "range_same_year": "{d1}. {m1} – {d2}. {m2} {year}",
        "note": "Ledighet per {date}. Den kan endre seg, så hvis noen av datoene passer, svar "
                "på denne e-posten, så hjelper vi deg med bestillingen.",
        "and": "og",
    },
}
# A plausible guest so the operator can preview a language nobody in the audience speaks.
SAMPLE_GUEST = {
    "first_name": "Ana", "property_name": "Apartamento de ejemplo", "bedrooms": 3,
    "last_stay_start": "2025-08-01", "stays": 2, "months": [7, 8],
}
VARIABLE_RE = re.compile(r"\{([a-z_]+)\}")
ASSETS = Path(__file__).parent / "assets"
# The letterhead opens the email; the company signature closes it, under the sign-off.
HEADER = ASSETS / "campaign_header.jpg"
SIGNATURE = ASSETS / "auto_reply_banner.png"


class CampaignError(ValueError):
    pass


def normalize_language(value: str | None) -> str | None:
    """The template language for an Avantio language value, or None when it is unknown."""
    if not value:
        return None
    folded = fold(value).replace("å", "a")
    folded = re.split(r"[-_ (/]", folded, maxsplit=1)[0].strip(".")
    return _ALIAS.get(folded)


def company_name() -> str:
    settings = get_settings()
    return (
        settings.campaign_from_name.strip() or settings.smtp_from_name.strip()
        or "Albir Confort Holidays"
    )


def sender_address() -> str:
    settings = get_settings()
    return settings.campaign_from.strip() or settings.smtp_from.strip()


def reply_to_address() -> str:
    return get_settings().campaign_reply_to.strip() or sender_address()


def sender() -> str:
    address = sender_address()
    return f"{company_name()} <{address}>" if address else company_name()


def site_url() -> str:
    return get_settings().auto_reply_banner_url.strip()


def public_base() -> str:
    settings = get_settings()
    return (
        settings.campaign_public_url.strip() or settings.public_base_url.strip()
        or settings.cors_origin.strip()
    ).rstrip("/")


def unsubscribe_url(token: str) -> str:
    return f"{public_base()}/api/public/campaigns/unsubscribe/{token}"


def default_offer() -> dict:
    """Availability campaigns carry no discount code unless the operator adds one."""
    return {"code": "", "valid_until": "", "cta_url": site_url()}


def season_label(filters: dict) -> str:
    """The target year, or the season when the months wrap over the new year: 2026-27."""
    target = int(filters.get("target_year") or date.today().year)
    month_from, month_to = filters.get("month_from"), filters.get("month_to")
    if month_from and month_to and month_from > month_to:
        return f"{target}-{str(target + 1)[-2:]}"
    return str(target)


def default_name(filters: dict, template: str = DEFAULT_TEMPLATE) -> str:
    prefix = "Escapadas" if template in ESCAPE_TEMPLATES else "Recuperación"
    return f"{prefix} {season_label(filters)}"


def view_filters(filters: dict) -> dict:
    return {key: filters[key] for key in FILTER_KEYS if filters.get(key) not in (None, "", [])}


def build_audience(db: Session, campaign: MailingCampaign) -> None:
    """Freeze who the campaign goes to, keeping the operator's own exclusions and tokens."""
    result = retention_view(db, **view_filters(campaign.filters), offset=0, limit=1_000_000)
    previous = {
        row.guest_key: row
        for row in db.scalars(
            select(MailingRecipient).where(MailingRecipient.campaign_id == campaign.id)
        )
    }
    suppressed = set(db.scalars(select(MailingSuppression.email)))
    sizes = campaign_windows.property_bedrooms(db)
    linked = [item["avantio_id"] for item in result["items"] if item.get("avantio_id")]
    first_names = dict(
        db.execute(
            select(Customer.avantio_id, Customer.first_name).where(
                Customer.avantio_id.in_(linked)
            )
        ).all()
    ) if linked else {}
    db.execute(delete(MailingRecipient).where(MailingRecipient.campaign_id == campaign.id))
    db.flush()
    seen: set[str] = set()
    for item in result["items"]:
        email = (item.get("email") or "").strip().lower() or None
        old = previous.get(item["key"])
        stays = [
            stay for stay in item.get("history", [])
            if stay["status"] in SOLD_STATUSES and not stay["is_garage"]
        ]
        if item.get("do_not_use"):
            reason = "do_not_use"
        elif item["match"] == "none":
            reason = "no_match"
        elif item["match"] == "ambiguous":
            reason = "ambiguous"
        elif not email:
            reason = "no_email"
        elif is_ota_email(email):
            reason = "ota_email"
        elif email in suppressed:
            reason = "suppressed"
        elif email in seen:
            reason = "duplicate_email"
        elif old is not None and old.exclusion_reason == "manual":
            reason = "manual"
        else:
            reason = None
        if reason is None:
            seen.add(email)
        language = normalize_language(item.get("language"))
        # History comes newest first: the email recalls the apartment of the last stay.
        last = stays[0] if stays else None
        first = first_names.get(item.get("avantio_id")) if item["match"] == "exact" else None
        db.add(MailingRecipient(
            campaign_id=campaign.id,
            guest_key=item["key"],
            display_name=item["display_name"],
            first_name=(first or "").strip() or None,
            avantio_id=item.get("avantio_id") if item["match"] == "exact" else None,
            email=email,
            language=language or FALLBACK_LANGUAGE,
            language_raw=(item.get("language") or None),
            data={
                "years": item["years"],
                "stays": item["stays"],
                "nights": item["nights"],
                "total": str(item["total"]),
                "last_stay_start": item["last_stay_start"].isoformat(),
                "last_stay_end": item["last_stay_end"].isoformat(),
                "property_id": item.get("property_id"),
                "property_name": item.get("property_name"),
                "last_property_id": last["property_id"] if last else item.get("property_id"),
                "last_property_name": (
                    last["property_name"] if last else item.get("property_name")
                ),
                # Bedrooms of that apartment, for the line and dates of its size.
                "bedrooms": sizes.get(
                    last["property_id"] if last else item.get("property_id")
                ),
                # Arrival months of their stays, to offer the dates they usually come.
                "months": sorted({stay["start_date"].month for stay in stays}),
                "channel": item.get("channel"),
                "country": item.get("country"),
                # The Avantio "Newsletters" flag, kept for the record; it no longer excludes.
                "email_opt_in": bool(item.get("email_opt_in")),
                "language_known": language is not None,
            },
            status="included" if reason is None else "excluded",
            exclusion_reason=reason,
            token=old.token if old is not None else secrets.token_urlsafe(24),
        ))
    campaign.audience_built_at = datetime.now(UTC)
    campaign.updated_at = campaign.audience_built_at


def audience_summary(db: Session, campaign: MailingCampaign) -> dict:
    rows = db.execute(
        select(
            MailingRecipient.status, MailingRecipient.exclusion_reason,
            MailingRecipient.language, MailingRecipient.data,
        ).where(MailingRecipient.campaign_id == campaign.id)
    ).all()
    content = campaign.content or {}
    reasons = {key: 0 for key in EXCLUSION_REASONS}
    languages: dict[str, int] = {}
    included = 0
    # Guests whose own language has no text (or is unknown) and get the English version.
    fallback = 0
    for status, reason, language, data in rows:
        if status == "included":
            included += 1
            languages[language] = languages.get(language, 0) + 1
            if language not in content or not (data or {}).get("language_known", True):
                fallback += 1
        elif reason in reasons:
            reasons[reason] += 1
    return {
        "candidates": len(rows),
        "included": included,
        "excluded": len(rows) - included,
        "fallback": fallback,
        "reasons": [
            {"reason": key, "label": label, "count": reasons[key]}
            for key, label in EXCLUSION_REASONS.items() if reasons[key]
        ],
        "languages": [
            {
                "language": code, "label": LANGUAGE_NAMES.get(code, code), "count": count,
                # Without a text of its own, the guest gets the English version.
                "sent_as": code if code in content else FALLBACK_LANGUAGE,
            }
            for code, count in sorted(languages.items(), key=lambda item: -item[1])
        ],
    }


def validate_content(content: dict) -> dict:
    clean: dict[str, dict] = {}
    for language, fields in content.items():
        if language not in LANGUAGES:
            raise CampaignError(f"Idioma no admitido: {language}")
        if not isinstance(fields, dict):
            raise CampaignError("Contenido no válido")
        entry = {}
        for field in CONTENT_FIELDS:
            value = str(fields.get(field) or "").replace("\r\n", "\n").strip()
            if len(value) > CONTENT_LIMITS[field]:
                raise CampaignError(
                    f"{LANGUAGE_NAMES[language]}: el campo {field} supera "
                    f"{CONTENT_LIMITS[field]} caracteres"
                )
            entry[field] = value
        clean[language] = entry
    if FALLBACK_LANGUAGE not in clean:
        raise CampaignError("La versión en inglés es obligatoria: es la que reciben los demás")
    return clean


def validate_offer(offer: dict) -> dict:
    code = str(offer.get("code") or "").strip().upper()
    if len(code) > 40 or not re.fullmatch(r"[A-Z0-9_-]*", code):
        raise CampaignError("El código solo admite letras, números y guiones (40 como máximo)")
    valid_until = str(offer.get("valid_until") or "").strip()
    if valid_until:
        try:
            date.fromisoformat(valid_until)
        except ValueError as exc:
            raise CampaignError("Fecha límite no válida") from exc
    url = str(offer.get("cta_url") or "").strip()
    if url:
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.netloc:
            raise CampaignError("El enlace del botón debe empezar por https://")
    return {"code": code, "valid_until": valid_until, "cta_url": url}


def _month_year(language: str, value: str | None) -> str:
    if not value:
        return ""
    day = date.fromisoformat(value)
    return MONTH_YEAR[language].format(month=MONTHS[language][day.month - 1], year=day.year)


def _full_date(language: str, value: str | None) -> str:
    if not value:
        return ""
    day = date.fromisoformat(value)
    return FULL_DATE[language].format(
        day=day.day, month=MONTHS[language][day.month - 1], year=day.year
    )


def _join(language: str, items: list[str]) -> str:
    if len(items) < 2:
        return "".join(items)
    return f"{', '.join(items[:-1])} {WINDOW_TEXT[language]['and']} {items[-1]}"


def _usual_months(language: str, guest: dict) -> str:
    months = list(guest.get("months") or [])
    if not months and guest.get("last_stay_start"):
        months = [date.fromisoformat(guest["last_stay_start"]).month]
    return _join(language, [MONTHS[language][month - 1] for month in sorted(months)])


def _date_range(language: str, start: str, end: str) -> str:
    """Arrival and departure, compact when both fall in the same month."""
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    if (first.year, first.month) == (last.year, last.month):
        return WINDOW_TEXT[language]["range_same_month"].format(
            d1=first.day, d2=last.day, month=MONTHS[language][first.month - 1], year=first.year
        )
    if first.year == last.year:
        return WINDOW_TEXT[language]["range_same_year"].format(
            d1=first.day, m1=MONTHS[language][first.month - 1],
            d2=last.day, m2=MONTHS[language][last.month - 1], year=first.year,
        )
    return f"{_full_date(language, start)} – {_full_date(language, end)}"


def _window_rows(language: str, windows: list[dict], property_name: str | None) -> list[dict]:
    text = WINDOW_TEXT[language]
    rows = []
    for window in windows:
        nights = (date.fromisoformat(window["end"]) - date.fromisoformat(window["start"])).days
        one, many = text["nights"]
        if window.get("own_free") and property_name:
            detail = text["own_free"].format(property=property_name)
        elif window.get("type_free") and window.get("bedrooms"):
            single, plural = text["type_free"]
            detail = (single if window["bedrooms"] == 1 else plural).format(n=window["bedrooms"])
        else:
            detail = text["others_free"]
        rows.append({
            "dates": _date_range(language, window["start"], window["end"]),
            "nights": (one if nights == 1 else many).format(n=nights),
            "detail": detail,
        })
    return rows


def room_line(fields: dict, size: int | None) -> str:
    """The raw line of the content for an apartment of ``size`` bedrooms, or nothing."""
    field = ROOM_LINES.get(size or 0)
    return fields.get(field, "") if field else ""


def _last_property(guest: dict) -> str | None:
    """The apartment of the last stay; the usual one for audiences built before it was kept."""
    return guest.get("last_property_name") or guest.get("property_name")


_NAME_PART = re.compile(r"([^\W\d_]+)")


def proper_name(name: str | None) -> str:
    """A first name as it is written, not as Avantio stores it: VLADIMIR → Vladimir,
    MARIA JOSÉ → Maria José, JEAN-PIERRE → Jean-Pierre, O'NEIL → O'Neil. A name already
    written in mixed case (McDonald, DeAnn) is kept as it is."""
    name = " ".join((name or "").split())
    if not name or (not name.isupper() and not name.islower()):
        return name
    return _NAME_PART.sub(lambda match: match.group(1).capitalize(), name.lower())


def _values(campaign: MailingCampaign, language: str, guest: dict) -> dict[str, str]:
    offer = campaign.offer or {}
    return {
        "nombre": proper_name(guest.get("first_name")),
        # No longer offered in the editor: kept so texts saved with it still render.
        "alojamiento": _last_property(guest) or CHROME[language]["property"],
        "ultima_estancia": _month_year(language, guest.get("last_stay_start")),
        "estancias": str(guest.get("stays") or ""),
        "mes_habitual": _usual_months(language, guest),
        "codigo": offer.get("code") or "",
        "valida_hasta": _full_date(language, offer.get("valid_until")),
    }


def _fill(template: str, values: dict[str, str], unknown: set[str]) -> str:
    def replace(match: re.Match) -> str:
        name = match.group(1)
        if name not in values:
            unknown.add(name)
            return match.group(0)
        return values[name]

    return VARIABLE_RE.sub(replace, template)


@lru_cache
def _image_data_uri(path: Path) -> str | None:
    import base64

    kind = "jpeg" if path.suffix.lower() in (".jpg", ".jpeg") else "png"
    try:
        return f"data:image/{kind};base64," + base64.b64encode(path.read_bytes()).decode()
    except OSError:
        return None


def _paragraphs(text: str, style: str) -> str:
    blocks = [block.strip() for block in re.split(r"\n\s*\n", text) if block.strip()]
    return "".join(
        f'<p style="{style}">{html.escape(block).replace(chr(10), "<br>")}</p>' for block in blocks
    )


FONT = "font-family:'Helvetica Neue',Helvetica,Arial,sans-serif;"
INK = "#1C1E1F"
MUTED = "#5B6066"
ACCENT = "#275A84"  # Deep blue of the letterhead; white text on it passes AA.
SUN = "#FFD23F"  # Sunny yellow of the badge: always a background, under dark text.
TERRACOTTA = "#B4472F"  # White text on it: 5.4:1; on the sand card it passes AA as text.
GOLD = "#F2B84B"  # Warm gold of the postcard stamp, under dark text.
# The look of each layout. "classic" is the blue letterhead; "postcard" swaps the cold blue
# and lemon yellow for sand, terracotta and gold, leaving the blue to the photo.
STYLES = {
    "classic": {
        "page": "#EAF1F7", "card": "#FFFFFF", "accent": ACCENT, "rule": SUN,
        "badge": f"background:{SUN};border-radius:999px;{FONT}font-size:14px;",
        "headline": f"{FONT}font-size:26px;", "offer_bg": "#EAF3FA", "box_bg": "#F4F8FC",
        "line": "#D3E3EF",
    },
    "postcard": {
        "page": "#EFE4D0", "card": "#FBF4E6", "accent": TERRACOTTA, "rule": TERRACOTTA,
        "badge": f"background:{GOLD};border:2px dashed {TERRACOTTA};border-radius:4px;{FONT}"
                 "font-size:13px;letter-spacing:1px;text-transform:uppercase;",
        "headline": "font-family:Georgia,'Times New Roman',serif;font-size:30px;",
        "offer_bg": "#FFFBF3", "box_bg": "#FFFBF3", "line": "#EADBC2",
    },
}


PUBLIC_ASSETS = {"header.jpg": HEADER, "signature.png": SIGNATURE}


def public_asset_url(name: str) -> str:
    return f"{public_base()}/api/public/campaigns/assets/{name}"


def _layout(
    language: str, parts: dict, unsubscribe: str, *, hosted_images: bool = False,
    style: str = "classic",
) -> str:
    """The email HTML. Images are embedded, or linked from AvantIA's public URL when the
    email is sent by another platform (``hosted_images``): webmail drops embedded images
    in bulk mail. ``parts`` may carry raw template markup around the free-dates block and
    each of its rows (``windows_open``/``windows_close``, ``open``/``close``), for the
    conditionals of an exported template; it is inserted as is, unescaped. ``style`` picks
    the colours and type of STYLES.
    """
    look = STYLES.get(style, STYLES["classic"])
    accent = look["accent"]
    chrome = CHROME[language]
    company = html.escape(company_name())
    site = site_url()
    letterhead = public_asset_url("header.jpg") if hosted_images else _image_data_uri(HEADER)
    header = ""
    if letterhead:
        image = (
            f'<img src="{letterhead}" width="600" alt="{company}" '
            'style="display:block;width:100%;max-width:600px;height:auto;border:0">'
        )
        if site:
            image = f'<a href="{html.escape(site)}" target="_blank">{image}</a>'
        header = f'<tr><td style="padding:0">{image}</td></tr>'
    else:
        header = (
            f'<tr><td style="padding:24px 32px 0;{FONT}font-size:18px;font-weight:bold;'
            f'color:{INK}">{company}</td></tr>'
        )
    paragraph = f"margin:0 0 16px;{FONT}font-size:16px;line-height:1.6;color:{INK}"
    offer_rows = ""
    if parts["offer"] or parts["code"]:
        code = ""
        if parts["code"]:
            code = (
                f'<p style="margin:14px 0 0;{FONT}font-size:13px;color:{MUTED}">'
                f'{html.escape(chrome["code"])}</p>'
                f'<p style="margin:4px 0 0"><span style="display:inline-block;padding:8px 14px;'
                f'border:2px dashed {accent};border-radius:6px;font-family:Consolas,Menlo,'
                f'monospace;font-size:20px;font-weight:bold;letter-spacing:2px;color:{INK};'
                f'background:#FFFFFF">{html.escape(parts["code"])}</span></p>'
            )
        deadline = ""
        if parts["valid_until"]:
            deadline = (
                f'<p style="margin:12px 0 0;{FONT}font-size:13px;line-height:1.5;color:{MUTED}">'
                f'{html.escape(chrome["valid_until"].format(date=parts["valid_until"]))}</p>'
            )
        offer_rows = (
            '<tr><td style="padding:8px 32px 8px">'
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'style="background:{look["offer_bg"]};border-left:4px solid {accent};'
            'border-radius:6px">'
            '<tr><td style="padding:18px 20px">'
            f'<p style="margin:0;{FONT}font-size:12px;font-weight:bold;letter-spacing:1px;'
            f'text-transform:uppercase;color:{accent}">{html.escape(chrome["offer_title"])}</p>'
            f'<p style="margin:6px 0 0;{FONT}font-size:20px;font-weight:bold;line-height:1.35;'
            f'color:{INK}">{html.escape(parts["offer"])}</p>'
            f"{code}{deadline}</td></tr></table></td></tr>"
        )
    window_rows = ""
    if parts["windows"]:
        # Plain text in a table, so the dates show even when images are blocked.
        cells = "".join(
            row.get("open", "")
            + f'<tr><td style="padding:12px 16px;border-top:1px solid {look["line"]}">'
            f'<p style="margin:0;{FONT}font-size:16px;font-weight:bold;line-height:1.4;'
            f'color:{INK}">{html.escape(row["dates"])}</p>'
            f'<p style="margin:2px 0 0;{FONT}font-size:14px;line-height:1.5;color:{MUTED}">'
            f'{html.escape(row["nights"])} · {html.escape(row["detail"])}</p></td></tr>'
            + row.get("close", "")
            for row in parts["windows"]
        )
        window_rows = (
            parts.get("windows_open", "")
            + '<tr><td style="padding:8px 32px 8px">'
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'style="background:{look["box_bg"]};border:1px solid {look["line"]};'
            'border-radius:6px">'
            '<tr><td style="padding:14px 16px 10px">'
            f'<p style="margin:0;{FONT}font-size:12px;font-weight:bold;letter-spacing:1px;'
            f'text-transform:uppercase;color:{accent}">'
            f'{html.escape(WINDOW_TEXT[language]["title"])}</p></td></tr>{cells}</table>'
            f'<p style="margin:10px 0 0;{FONT}font-size:13px;line-height:1.5;color:{MUTED}">'
            f'{html.escape(parts["windows_note"])}</p></td></tr>'
            + parts.get("windows_close", "")
        )
    button = ""
    if parts["cta_label"] and parts["cta_url"]:
        # The colour and padding live on the cell: Outlook ignores the padding of a link,
        # which left only the text on a coloured strip.
        button = (
            '<tr><td align="center" style="padding:20px 32px 8px">'
            '<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
            f'<td align="center" bgcolor="{accent}" style="background:{accent};'
            'border-radius:6px;padding:14px 28px">'
            f'<a href="{html.escape(parts["cta_url"])}" target="_blank" '
            f'style="display:inline-block;{FONT}font-size:16px;font-weight:bold;'
            'line-height:20px;color:#FFFFFF;text-decoration:none">'
            f'{html.escape(parts["cta_label"])}</a></td></tr></table></td></tr>'
        )
    badge = underline = ""
    headline_top = "24px"
    if parts.get("badge"):
        # A yellow label and a short yellow rule under the headline. Tables, not divs, so
        # Outlook keeps the size of the rule.
        badge = (
            '<tr><td style="padding:24px 32px 0"><span style="display:inline-block;'
            f'padding:6px 14px;{look["badge"]}font-weight:bold;line-height:1.4;'
            f'color:{INK}">{html.escape(parts["badge"])}'
            "</span></td></tr>"
        )
        headline_top = "14px"
        underline = (
            '<table role="presentation" cellpadding="0" cellspacing="0" style="margin-top:12px">'
            f'<tr><td width="64" height="5" style="width:64px;height:5px;background:{look["rule"]};'
            'border-radius:3px;font-size:0;line-height:0">&nbsp;</td></tr></table>'
        )
    room = ""
    if parts.get("room_line"):
        room = (
            parts.get("room_line_open", "")
            + f'<p style="{paragraph}">{html.escape(parts["room_line"])}</p>'
            + parts.get("room_line_close", "")
        )
    signature = html.escape(chrome["signature"].format(company=company_name()))
    signature_image = ""
    signature_banner = (
        public_asset_url("signature.png") if hosted_images else _image_data_uri(SIGNATURE)
    )
    if signature_banner:
        signature_image = (
            f'<img src="{signature_banner}" width="420" alt="{company}" '
            'style="display:block;width:100%;max-width:420px;height:auto;border:0;'
            'margin:20px 0 0">'
        )
    site_line = ""
    if site:
        shown = re.sub(r"^https?://", "", site).strip("/")
        site_line = (
            f' · <a href="{html.escape(site)}" target="_blank" style="color:{MUTED}">'
            f"{html.escape(shown)}</a>"
        )
    return (
        "<!doctype html>"
        f'<html lang="{language}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{html.escape(parts['subject'])}</title></head>"
        f'<body style="margin:0;padding:0;background:{look["page"]}">'
        '<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent">'
        f"{html.escape(parts['preheader'])}</div>"
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'style="background:{look["page"]}"><tr><td align="center" style="padding:24px 12px">'
        # Outlook for Windows ignores max-width: this fixed 600px frame, which only it reads,
        # keeps the card as wide as the letterhead instead of the whole window.
        '<!--[if mso]><table role="presentation" width="600" align="center" cellpadding="0" '
        'cellspacing="0" border="0"><tr><td><![endif]-->'
        '<table role="presentation" width="600" cellpadding="0" cellspacing="0" '
        f'style="width:100%;max-width:600px;background:{look["card"]};border-radius:10px;'
        'overflow:hidden">'
        f"{header}"
        f"{badge}"
        f'<tr><td style="padding:{headline_top} 32px 4px"><h1 style="margin:0;'
        f'{look["headline"]}line-height:1.25;font-weight:bold;color:{INK}">'
        f'{html.escape(parts["headline"])}</h1>{underline}</td></tr>'
        f'<tr><td style="padding:18px 32px 0">'
        f'<p style="{paragraph}">{parts.get("greeting_html") or html.escape(parts["greeting"])}'
        "</p>"
        f'{_paragraphs(parts["body"], paragraph)}{room}</td></tr>'
        f"{window_rows}{offer_rows}{button}"
        f'<tr><td style="padding:24px 32px 32px"><p style="margin:0;{FONT}font-size:16px;'
        f'line-height:1.6;color:{INK}">{signature.replace(chr(10), "<br>")}</p>'
        f"{signature_image}</td></tr>"
        "</table>"
        '<table role="presentation" width="600" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:600px"><tr><td style="padding:18px 32px;'
        f'{FONT}font-size:12px;line-height:1.6;color:{MUTED};text-align:center">'
        f'{html.escape(chrome["reason"])}<br>'
        f'<a href="{html.escape(unsubscribe)}" target="_blank" style="color:{MUTED}">'
        f'{html.escape(chrome["unsubscribe"])}</a>{site_line}<br>{company}'
        "</td></tr></table><!--[if mso]></td></tr></table><![endif]-->"
        "</td></tr></table></body></html>"
    )


def _text(language: str, parts: dict, unsubscribe: str) -> str:
    chrome = CHROME[language]
    lines = [parts["badge"], ""] if parts.get("badge") else []
    lines += [parts["greeting"], "", parts["body"], ""]
    if parts.get("room_line"):
        lines += [parts["room_line"], ""]
    if parts["offer"]:
        lines += [f"{chrome['offer_title']}: {parts['offer']}"]
    if parts["code"]:
        lines += [f"{chrome['code']}: {parts['code']}"]
    if parts["valid_until"]:
        lines += [chrome["valid_until"].format(date=parts["valid_until"])]
    if parts["windows"]:
        lines += [WINDOW_TEXT[language]["title"].upper()]
        for row in parts["windows"]:
            lines += [f"- {row['dates']} ({row['nights']}): {row['detail']}"]
        lines += [parts["windows_note"]]
    if parts["cta_label"] and parts["cta_url"]:
        lines += ["", f"{parts['cta_label']}: {parts['cta_url']}"]
    lines += ["", chrome["signature"].format(company=company_name()), "", "--",
              chrome["reason"], f"{chrome['unsubscribe']}: {unsubscribe}"]
    return "\n".join(lines).strip() + "\n"


def render(
    campaign: MailingCampaign, *, language: str, recipient: MailingRecipient | None = None,
    availability: dict[str, dict] | None = None, today: date | None = None,
    test: bool = False, sample_bedrooms: int | None = None, hosted_images: bool = False,
    sample_guest: dict | None = None,
) -> dict:
    """The email as the guest would get it: subject, preheader, HTML and plain text.

    ``availability`` (from campaign_windows.window_availability) says which apartments are
    free in each window; without it every window counts as open. A ``test`` email (sent
    to the team) gets an unsubscribe link that leads nowhere, so clicking it cannot
    unsubscribe the guest whose version was sent. ``hosted_images`` links the letterhead
    and signature from the public URL instead of embedding them, for emails sent by Brevo.
    """
    content = campaign.content or {}
    if recipient is not None:
        wanted = recipient.language
        guest = {"first_name": recipient.first_name, **(recipient.data or {})}
        token = "prueba" if test else recipient.token
    else:
        wanted = language
        guest = dict(SAMPLE_GUEST)
        # The operator can change the example guest to see every variant of the email.
        guest.update(sample_guest or {})
        if sample_bedrooms:
            guest["bedrooms"] = sample_bedrooms
        token = "ejemplo"
    used = wanted if wanted in content else FALLBACK_LANGUAGE
    if used not in content:
        raise CampaignError("La campaña no tiene texto en inglés")
    fields = content[used]
    values = _values(campaign, used, guest)
    unknown: set[str] = set()
    with_name, without_name = CHROME[used]["greeting"]
    parts = {
        field: _fill(fields.get(field, ""), values, unknown) for field in CONTENT_FIELDS
    }
    parts.update(
        greeting=with_name.format(name=values["nombre"]) if values["nombre"] else without_name,
        code=values["codigo"],
        valid_until=values["valida_hasta"],
        cta_url=(campaign.offer or {}).get("cta_url") or "",
    )
    windows = list(campaign.windows or [])
    sizes = next(iter((availability or {}).values()), {}).get("bedrooms")
    parts["room_line"] = _fill(
        room_line(fields, guest_bedrooms(guest, sizes)), values, unknown
    )
    chosen = pick_windows(windows, availability, guest)
    parts.update(
        windows=_window_rows(used, chosen, _last_property(guest)),
        windows_note=WINDOW_TEXT[used]["note"].format(
            date=_full_date(used, (today or date.today()).isoformat())
        ),
    )
    unsubscribe = unsubscribe_url(token)
    warnings = []
    # A campaign without dates is allowed (an announcement); the email simply has no table.
    if windows and not chosen:
        warnings.append("Ninguna de las fechas ofrecidas tiene apartamentos libres")
    if unknown:
        warnings.append(
            "Variables desconocidas: " + ", ".join(f"{{{name}}}" for name in sorted(unknown))
        )
    if not parts["subject"]:
        warnings.append("Falta el asunto")
    if not parts["body"]:
        warnings.append("Falta el texto del mensaje")
    if parts["cta_label"] and not parts["cta_url"]:
        warnings.append("El botón no se muestra: falta el enlace")
    if "{codigo}" in "".join(fields.values()) and not values["codigo"]:
        warnings.append("El texto usa {codigo} pero la oferta no tiene código")
    if "{valida_hasta}" in "".join(fields.values()) and not values["valida_hasta"]:
        warnings.append("El texto usa {valida_hasta} pero la oferta no tiene fecha límite")
    if recipient is not None and wanted != used:
        warnings.append(
            f"Sin texto en {LANGUAGE_NAMES.get(wanted, wanted).lower()}: recibe la versión "
            "en inglés"
        )
    return {
        "language": used,
        "requested_language": wanted,
        "sample": recipient is None,
        "from": sender(),
        "to": recipient.email if recipient is not None else None,
        "subject": parts["subject"],
        "preheader": parts["preheader"],
        "html": _layout(
            used, parts, unsubscribe, hosted_images=hosted_images,
            style=template_style(campaign.template),
        ),
        "text": _text(used, parts, unsubscribe),
        "unsubscribe_url": unsubscribe,
        "windows": [
            {key: item[key] for key in ("id", "start", "end", "own_free", "month_match")}
            for item in chosen
        ],
        "warnings": warnings,
    }


def unsubscribe_page(language: str, *, state: str, token: str = "") -> str:
    """A small standalone page in the guest's language: confirm, done or invalid link."""
    chrome = CHROME.get(language, CHROME[FALLBACK_LANGUAGE])
    company = html.escape(company_name())
    if state == "confirm":
        body = (
            f'<p style="margin:0 0 20px">{html.escape(chrome["unsubscribe_question"])}</p>'
            f'<form method="post" action="{html.escape(unsubscribe_url(token))}">'
            f'<button type="submit" style="padding:12px 22px;border:0;border-radius:6px;'
            f'background:{ACCENT};color:#FFFFFF;font-size:16px;font-weight:bold;cursor:pointer">'
            f'{html.escape(chrome["unsubscribe_button"])}</button></form>'
        )
    elif state == "done":
        done = chrome["unsubscribe_done"].format(company=company_name())
        body = f'<p style="margin:0">{html.escape(done)}</p>'
    else:
        body = f'<p style="margin:0">{html.escape(chrome["invalid"])}</p>'
    return (
        f'<!doctype html><html lang="{language}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="robots" content="noindex">'
        f"<title>{company}</title></head>"
        f'<body style="margin:0;background:#EAF1F7;{FONT}color:{INK}">'
        '<main style="max-width:520px;margin:48px auto;padding:32px;background:#FFFFFF;'
        'border-radius:10px;font-size:16px;line-height:1.6">'
        f'<p style="margin:0 0 16px;font-size:18px;font-weight:bold">{company}</p>'
        f"{body}</main></body></html>"
    )


def unsubscribe(db: Session, token: str) -> MailingRecipient | None:
    recipient = db.scalar(select(MailingRecipient).where(MailingRecipient.token == token))
    if recipient is None or not recipient.email:
        return None
    if db.scalar(
        select(MailingSuppression.id).where(MailingSuppression.email == recipient.email)
    ) is None:
        db.add(MailingSuppression(
            email=recipient.email, reason="unsubscribe", campaign_id=recipient.campaign_id
        ))
    return recipient
