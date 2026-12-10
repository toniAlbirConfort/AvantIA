"""Guests to win back: stayed with us in earlier years and have no booking this year.

Reservation snapshots carry only the guest name (the occupant, or the customer when
the occupant is blank), not the Avantio customer id. Guests are therefore grouped by
their accent and case insensitive name, and each group is linked to the customer
directory by exact name. Records of the same person are then joined: same DNI/ID, or
same phone with one name contained in the other (Avantio often holds a direct record
and a Booking one for the same guest). The link quality travels with every row so
nobody contacts the wrong person: ``exact`` (one person, perhaps several records),
``ambiguous`` (several people) or ``none``.

Information requests count too (app.followups): a guest who asked for information for
the target year (arrival that year), or asked that year for later dates, already talked to
us that year and is no one to win back, whatever the request's status: the guest leaves the
list and its campaigns. A request only counts for its arrival year, so a stay asked for
December 2026 - January 2027 hides the guest in 2026 but not in 2027. With a month range,
requests for other months of the target year are listed instead, like bookings.

A request the team declined in Avantio ("Petición desestimada") and a booking the owner
cancelled ("Cancelada propietario") hide the guest the same way, for the same dates. An
ordinary cancellation does not: the guest decided not to come and is one to win back.

A household books under any of its names: a couple shares one email, and the stay this year
may be in the partner's name. Reservations sharing the customer id or a non-OTA email of the
guest's own reservations count as the guest's for the target year (see ``_households``). An
email or id used by more than ``HOUSEHOLD_MAX_NAMES`` names belongs to an agency or a group
organiser, not to one household, and joins nobody.

A month range that wraps over the new year (December-January) is one season: the target
year 2026 means December 2026 to January 2027, and every reference year counts its own
winter the same way (see ``season_year``).

Such a season reaches into the next year, so it is stricter: any reservation of the guest
or their household, in any status (cancelled, request, abandoned cart...), arriving in the
target year or the next one leaves the guest out. Someone who talked to us about those
dates in any way is no one to send a win-back email. With December-January 2026, any record
from January 2026 to December 2027 counts.

Garages and parking spaces are extras, not stays: they never count towards stays, nights,
amount, years or the latest stay, and a guest who only rented garages is not listed. The
history still carries them, flagged ``is_garage``, so the view can show them on demand.
Guests whose name, or any linked customer card, carries Avantio's "(NO USAR)" mark stay in
the list flagged ``do_not_use``; campaigns never email them (app.campaigns).
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics import SOLD_STATUSES, channel_of, is_parking
from app.customers import fold, is_do_not_use, is_ota_email
from app.followups import followup_kind, followups_for, inquiry_state
from app.models import Customer, PropertySnapshot, ReservationDetail
from app.planning import consolidated_reservations, latest_source_batch

# Any of these in the target year means the guest has already booked again.
ACTIVE_STATUSES = SOLD_STATUSES | {"pre_reservation"}
# These hide the guest like an information request: a declined request, a stay the owner cancelled.
DECLINED_STATUSES = frozenset({"dismissed", "owner_cancelled"})
PLACEHOLDER_NAMES = {"huesped sin nombre", "no disponible", "uso de propietario"}
CHANNELS = ("Directo", "Booking", "Expedia / Hotelbeds", "Airbnb", "Agencias y otros")
CONTACT_FILTERS = ("any", "email", "phone", "opt_in")
MAX_BASE_YEARS = 12
# An email or customer id shared by more names than this is an agency's or a group's.
HOUSEHOLD_MAX_NAMES = 3
INQUIRY_NOTE_MAX = 200


def _document_key(value: str | None) -> str | None:
    key = re.sub(r"[^0-9A-Z]", "", (value or "").upper())
    return key if len(key) >= 5 else None


def _phone_key(value: str | None) -> str | None:
    """Digits only, without the 00 or +34 prefix, so 600123456 and +34 600 12 34 56 match."""
    digits = re.sub(r"\D", "", value or "")
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("34") and len(digits) == 11:
        digits = digits[2:]
    return digits if len(digits) >= 9 else None


def _name_words(value: str | None) -> frozenset[str]:
    return frozenset(re.findall(r"\w+", fold(value or "")))


@dataclass
class _CustomerIndex:
    by_name: dict[str, list[dict]] = dataclass_field(default_factory=lambda: defaultdict(list))
    by_document: dict[str, list[dict]] = dataclass_field(default_factory=lambda: defaultdict(list))
    by_phone: dict[str, list[dict]] = dataclass_field(default_factory=lambda: defaultdict(list))


def _customer_index(db: Session) -> _CustomerIndex:
    rows = db.execute(
        select(
            Customer.avantio_id, Customer.display_name, Customer.first_name,
            Customer.last_name, Customer.email, Customer.phone, Customer.phone_alt1,
            Customer.phone_alt2, Customer.language, Customer.country, Customer.email_opt_in,
            Customer.document_number, Customer.registered_on,
        )
    )
    index = _CustomerIndex()
    for row in rows:
        phones = [row.phone, row.phone_alt1, row.phone_alt2]
        customer = {
            "avantio_id": row.avantio_id,
            "email": row.email,
            "phone": next((phone for phone in phones if phone), None),
            "language": row.language,
            "country": row.country,
            "email_opt_in": row.email_opt_in,
            "document": _document_key(row.document_number),
            "phones": {key for key in map(_phone_key, phones) if key},
            "words": _name_words(row.display_name),
            "registered_on": row.registered_on,
            "do_not_use": is_do_not_use(row.display_name),
        }
        short = " ".join(part for part in (row.first_name, row.last_name) if part)
        for key in {fold(row.display_name), fold(short)} - {""}:
            index.by_name[key].append(customer)
        if customer["document"]:
            index.by_document[customer["document"]].append(customer)
        for phone in customer["phones"]:
            index.by_phone[phone].append(customer)
    return index


def _same_person(a: dict, b: dict) -> bool:
    """Same DNI/ID, or a shared phone and one full name contained in the other.

    The name test keeps relatives sharing the home phone apart: "Ana Ruiz Gil"
    joins "Maria Ana Ruiz Gil", "Juan Ruiz Gil" does not. Two different
    DNIs are always two people.
    """
    if a["document"] and b["document"]:
        return a["document"] == b["document"]
    if not a["phones"] & b["phones"]:
        return False
    small, large = sorted((a["words"], b["words"]), key=len)
    return len(small) >= 2 and small <= large


def _merge(records: list[dict]) -> dict:
    """One contact for several records of the same guest, taken from the fullest one."""
    def score(item: dict) -> tuple:
        email = item["email"] or ""
        return (
            bool(email) and not is_ota_email(email), bool(item["document"]), bool(email),
            bool(item["phone"]), item["registered_on"] or date.min, item["avantio_id"],
        )

    ranked = sorted(records, key=score, reverse=True)
    best = ranked[0]
    email = best["email"]
    # Consent belongs to the address: a refusal on any record with that email wins.
    consents = [
        item["email_opt_in"] for item in records
        if email and (item["email"] or "").strip().lower() == email.strip().lower()
    ]
    return {
        "avantio_id": best["avantio_id"],
        "email": email,
        "phone": next((item["phone"] for item in ranked if item["phone"]), None),
        "language": next((item["language"] for item in ranked if item["language"]), None),
        "country": next((item["country"] for item in ranked if item["country"]), None),
        "email_opt_in": (
            False if False in consents else True if True in consents else best["email_opt_in"]
        ),
    }


def _link(index: _CustomerIndex, key: str) -> dict:
    """Customers named like the guest, plus records of the same people found by DNI or phone.

    ``candidates`` counts people, ``records`` the customer records behind them.
    """
    found = {item["avantio_id"]: item for item in index.by_name.get(key, [])}
    if not found:
        return {
            "match": "none", "customer": None, "candidates": 0, "records": 0,
            "do_not_use": False,
        }
    queue = list(found.values())
    while queue:
        current = queue.pop()
        neighbours = list(index.by_document.get(current["document"], []))
        for phone in current["phones"]:
            neighbours.extend(index.by_phone.get(phone, []))
        for other in neighbours:
            if other["avantio_id"] not in found and _same_person(current, other):
                found[other["avantio_id"]] = other
                queue.append(other)

    # Group the records into people (connected components of _same_person).
    people: list[list[dict]] = []
    for record in found.values():
        joined = [person for person in people if any(_same_person(record, item) for item in person)]
        merged = [record] + [item for person in joined for item in person]
        people = [person for person in people if person not in joined] + [merged]
    # One record marked "no usar" is enough: the guest is not to be contacted.
    do_not_use = any(item["do_not_use"] for item in found.values())
    if len(people) == 1:
        return {
            "match": "exact", "customer": _merge(people[0]),
            "candidates": 1, "records": len(found), "do_not_use": do_not_use,
        }
    return {
        "match": "ambiguous", "customer": None,
        "candidates": len(people), "records": len(found), "do_not_use": do_not_use,
    }


def _households(db: Session, reservations: list) -> dict[str, set[str]]:
    """Other guest names that book with the same customer id or email, per guest name.

    Only identities used by at most HOUSEHOLD_MAX_NAMES names join guests; OTA relay
    addresses never do (Booking gives every reservation its own).
    """
    details = {
        row.locator: row for row in db.execute(select(
            ReservationDetail.locator, ReservationDetail.customer_avantio_id,
            ReservationDetail.customer_email, ReservationDetail.occupant_email,
        ))
    }
    names: dict[str, set[str]] = defaultdict(set)
    for row in reservations:
        key = fold(row.display_name)
        detail = details.get(row.locator)
        if not key or key in PLACEHOLDER_NAMES or detail is None:
            continue
        if detail.customer_avantio_id:
            names[f"id:{detail.customer_avantio_id}"].add(key)
        for email in (detail.customer_email, detail.occupant_email):
            email = (email or "").strip().lower()
            if email and not is_ota_email(email):
                names[f"email:{email}"].add(key)
    households: dict[str, set[str]] = defaultdict(set)
    for keys in names.values():
        if 1 < len(keys) <= HOUSEHOLD_MAX_NAMES:
            for key in keys:
                households[key] |= keys - {key}
    return households


def _mode(values: list[str]) -> str | None:
    return Counter(values).most_common(1)[0][0] if values else None


def month_span(month_from: int | None, month_to: int | None) -> set[int] | None:
    """Arrival months to keep; a range like December-February wraps over the new year."""
    if month_from is None and month_to is None:
        return None
    if month_from is None or month_to is None:
        raise ValueError("Indica el mes inicial y el final")
    if not (1 <= month_from <= 12 and 1 <= month_to <= 12):
        raise ValueError("Los meses van del 1 al 12")
    if month_from <= month_to:
        return set(range(month_from, month_to + 1))
    return set(range(month_from, 13)) | set(range(1, month_to + 1))


def season_year(day: date, month_from: int | None, month_to: int | None) -> int:
    """The year a stay counts for: a range that wraps over the new year is one season.

    With December-January, January 2027 belongs to the 2026 season (December 2026 to
    January 2027), so the target year 2026 covers that whole winter, and so do the
    reference years for theirs. Without a wrapping range it is the calendar year.
    """
    if month_from and month_to and month_from > month_to and day.month <= month_to:
        return day.year - 1
    return day.year


def retention_view(
    db: Session,
    *,
    target_year: int | None = None,
    base_years: list[int] | None = None,
    min_stays: int = 1,
    channel: str | None = None,
    contact: str = "any",
    q: str = "",
    month_from: int | None = None,
    month_to: int | None = None,
    offset: int = 0,
    limit: int = 50,
    today: date | None = None,
) -> dict:
    months = month_span(month_from, month_to)
    today = today or date.today()
    target = target_year or today.year
    years = sorted(set(base_years or range(target - 3, target)))
    if not years or any(year >= target for year in years):
        raise ValueError("Los años de referencia deben ser anteriores al año objetivo")
    if len(years) > MAX_BASE_YEARS:
        raise ValueError(f"Elige como máximo {MAX_BASE_YEARS} años de referencia")
    if channel and channel not in CHANNELS:
        raise ValueError("Canal no reconocido")
    if contact not in CONTACT_FILTERS:
        raise ValueError("Filtro de contacto no reconocido")

    empty = {
        "items": [], "total": 0, "offset": offset, "limit": limit, "has_snapshot": False,
        "target_year": target, "base_years": years, "channels": list(CHANNELS),
        "summary": {
            "guests": 0, "linked": 0, "with_email": 0, "opt_in": 0, "open_inquiries": 0,
            "dismissed_inquiries": 0, "lapsed_inquiries": 0, "owner_cancelled": 0,
            "household": 0, "season_records": 0,
        },
        "years_available": [],
        "months": None if months is None else [month_from, month_to],
    }
    batch = latest_source_batch(db, "reservations")
    if batch is None:
        return empty

    stays: dict[str, list] = defaultdict(list)
    returning: set[str] = set()
    # With a month range, only a booking for those months in the target year means the
    # guest is back; bookings for other months are listed so the offer can mention them.
    other_bookings: dict[str, list] = defaultdict(list)
    # Active bookings (pre-reservations included) per arrival year, so the view can
    # show which years have data, future ones too.
    per_year: Counter[int] = Counter()
    # Information requests that hide the guest: for the target year (within the month
    # range) or asked that year for later dates. Those for other months are only listed.
    inquiries: dict[str, list] = defaultdict(list)
    other_inquiries: dict[str, list] = defaultdict(list)

    def in_months(day: date) -> bool:
        return months is None or day.month in months

    def season(day: date) -> int:
        return season_year(day, month_from, month_to)

    # A season over the new year: any record in the target year or the next one counts.
    wraps = bool(month_from and month_to and month_from > month_to)
    season_records: set[str] = set()

    reservations = list(consolidated_reservations(db, batch).values())
    for row in reservations:
        key = fold(row.display_name)
        if not key or key in PLACEHOLDER_NAMES:
            continue
        if wraps and row.start_date.year in (target, target + 1):
            season_records.add(key)
        active = row.status in ACTIVE_STATUSES
        if (row.status == "inquiry" or row.status in DECLINED_STATUSES) and (
            (season(row.start_date) == target and in_months(row.start_date))
            or (
                months is None and row.start_date.year > target
                and row.created_on and row.created_on.year == target
            )
        ):
            inquiries[key].append(row)
        elif row.status == "inquiry" and season(row.start_date) == target:
            other_inquiries[key].append(row)
        if active and in_months(row.start_date):
            per_year[season(row.start_date)] += 1
        if active and season(row.start_date) == target:
            if in_months(row.start_date):
                returning.add(key)
            else:
                other_bookings[key].append(row)
        elif active and months is None and row.created_on and row.created_on.year == target:
            returning.add(key)
        elif (
            row.status in SOLD_STATUSES and season(row.start_date) in years
            and in_months(row.start_date)
        ):
            stays[key].append(row)

    property_batch = latest_source_batch(db, "properties")
    properties = [] if property_batch is None else db.execute(
        select(PropertySnapshot.property_id, PropertySnapshot.name, PropertySnapshot.category)
        .where(PropertySnapshot.batch_id == property_batch.id)
    ).all()
    property_names = {row.property_id: row.name for row in properties}
    categories = {row.property_id: row.category for row in properties}

    def is_garage(property_id: str) -> bool:
        return is_parking(categories.get(property_id), property_names.get(property_id, property_id))

    households = _households(db, reservations)
    # Requests of the guest's household count too, so read their status as well.
    relevant = set(stays).union(*(households.get(key, set()) for key in stays))
    asked = [row for key, rows in inquiries.items() if key in relevant for row in rows]
    listed = [row for key, rows in other_inquiries.items() if key in stays for row in rows]
    locators = {row.locator for row in asked + listed}
    statuses = followups_for(db, locators)
    notes = {} if not locators else dict(db.execute(
        select(ReservationDetail.locator, ReservationDetail.comments)
        .where(ReservationDetail.locator.in_(locators))
    ).all())
    # Any such request hides the guest; the summary tells why, the request in progress
    # first, then a dismissed one, then one whose dates passed without either, then a stay
    # the owner cancelled.
    rank = {"open": 0, "dismissed": 1, "lapsed": 2, "owner_cancelled": 3}
    hidden_by: dict[str, str] = {}
    for row in asked:
        if row.status == "dismissed":
            state = "dismissed"
        elif row.status == "owner_cancelled":
            state = "owner_cancelled"
        else:
            state = inquiry_state(
                row.start_date, statuses.get(row.locator), notes.get(row.locator), today
            )
        key = fold(row.display_name)
        if key not in hidden_by or rank[state] < rank[hidden_by[key]]:
            hidden_by[key] = state

    index = _customer_index(db)
    needle = fold(q)
    items = []
    hidden = Counter()
    for key, booked in stays.items():
        rows = [row for row in booked if not is_garage(row.property_id)]
        if key in returning or not rows or len(rows) < min_stays:
            continue
        channels = [channel_of(row.portal) for row in rows]
        main_channel = _mode(channels)
        if channel and main_channel != channel:
            continue
        if needle and needle not in key:
            continue
        link = _link(index, key)
        customer = link["customer"] or {}
        if contact == "email" and not customer.get("email"):
            continue
        if contact == "phone" and not customer.get("phone"):
            continue
        if contact == "opt_in" and not (customer.get("email") and customer.get("email_opt_in")):
            continue
        if key in hidden_by:
            hidden[hidden_by[key]] += 1
            continue
        # Someone of the household already booked or asked under another name.
        household = households.get(key, set())
        if household & returning or household & hidden_by.keys():
            hidden["household"] += 1
            continue
        if key in season_records or household & season_records:
            hidden["season_records"] += 1
            continue
        latest = max(rows, key=lambda row: row.start_date)
        main_property = _mode([row.property_id for row in rows])
        items.append({
            "key": key,
            "display_name": latest.display_name,
            "years": sorted({season(row.start_date) for row in rows}),
            "stays": len(rows),
            "nights": sum(row.nights for row in rows),
            "total": sum((row.total for row in rows), Decimal(0)),
            "last_stay_start": latest.start_date,
            "last_stay_end": latest.end_date,
            "last_locator": latest.locator,
            "channel": main_channel,
            "property_id": main_property,
            "property_name": property_names.get(main_property, main_property),
            "match": link["match"],
            "candidates": link["candidates"],
            "records": link["records"],
            # The guest's name or a linked customer card says "no usar": never emailed.
            "do_not_use": is_do_not_use(key) or link["do_not_use"],
            "target_bookings": [
                {
                    "locator": row.locator, "start_date": row.start_date,
                    "end_date": row.end_date, "status": row.status,
                }
                for row in sorted(other_bookings.get(key, []), key=lambda row: row.start_date)
            ],
            # Requests for other months of the target year, with the team's note.
            "inquiries": [
                {
                    "locator": row.locator, "start_date": row.start_date,
                    "end_date": row.end_date, "created_on": row.created_on,
                    "follow_status": statuses.get(row.locator),
                    "follow_kind": followup_kind(statuses.get(row.locator)),
                    "note": (notes.get(row.locator) or "").strip()[:INQUIRY_NOTE_MAX] or None,
                }
                for row in sorted(other_inquiries.get(key, []), key=lambda row: row.start_date)
            ],
            # Every stay, garages included, newest first, so the row can unfold its history.
            "history": [
                {
                    "locator": row.locator,
                    "start_date": row.start_date,
                    "end_date": row.end_date,
                    "nights": row.nights,
                    "guests": row.adults + row.children + row.infants,
                    "property_id": row.property_id,
                    "property_name": property_names.get(row.property_id, row.property_id),
                    "is_garage": is_garage(row.property_id),
                    "status": row.status,
                    "channel": channel_of(row.portal),
                    "portal": row.portal,
                    "created_on": row.created_on,
                    "total": row.total,
                }
                for row in sorted(booked, key=lambda row: (row.start_date, row.locator), reverse=True)
            ],
            **{
                field: customer.get(field)
                for field in ("avantio_id", "email", "phone", "language", "country", "email_opt_in")
            },
        })

    items.sort(key=lambda item: (
        -item["stays"], -item["total"], -item["last_stay_start"].toordinal(), item["key"],
    ))
    return {
        **empty,
        "items": items[offset : offset + limit],
        "total": len(items),
        "has_snapshot": True,
        "summary": {
            "guests": len(items),
            "linked": sum(1 for item in items if item["match"] == "exact"),
            "with_email": sum(1 for item in items if item["email"]),
            "opt_in": sum(1 for item in items if item["email"] and item["email_opt_in"]),
            "open_inquiries": hidden["open"],
            "dismissed_inquiries": hidden["dismissed"],
            "lapsed_inquiries": hidden["lapsed"],
            "owner_cancelled": hidden["owner_cancelled"],
            "household": hidden["household"],
            "season_records": hidden["season_records"],
        },
        "years_available": [
            {"year": year, "reservations": count} for year, count in sorted(per_year.items())
        ],
    }


MATCH_LABELS = {"exact": "Ficha única", "ambiguous": "Varias fichas", "none": "Sin ficha"}
CSV_COLUMNS = (
    ("Huésped", "display_name"), ("Años", "years"), ("Estancias", "stays"),
    ("Noches", "nights"), ("Importe total", "total"), ("Última entrada", "last_stay_start"),
    ("Último localizador", "last_locator"), ("Canal habitual", "channel"),
    ("Alojamiento habitual", "property_name"), ("Enlace con ficha", "match"),
    ("Id cliente", "avantio_id"), ("E-mail", "email"), ("Teléfono", "phone"),
    ("Idioma", "language"), ("País", "country"), ("Newsletters", "email_opt_in"),
    ("Petición de información", "inquiries"),
)


def retention_csv(items: list[dict]) -> str:
    """Semicolon separated with BOM, so Spanish Excel opens it with accents and columns."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(label for label, _ in CSV_COLUMNS)
    for item in items:
        values = []
        for _, field in CSV_COLUMNS:
            value = item[field]
            if field == "years":
                value = ", ".join(str(year) for year in value)
            elif field == "inquiries":
                value = " | ".join(
                    " · ".join(part for part in (
                        inquiry["start_date"].strftime("%d/%m/%Y"),
                        inquiry["follow_status"], inquiry["note"],
                    ) if part)
                    for inquiry in value
                )
            elif field == "match":
                value = MATCH_LABELS[value]
            elif field == "email_opt_in":
                value = "" if value is None else "Sí" if value else "No"
            elif field == "total":
                value = f"{value:.2f}".replace(".", ",")
            elif isinstance(value, date):
                value = value.strftime("%d/%m/%Y")
            values.append("" if value is None else value)
        writer.writerow(values)
    return "\ufeff" + buffer.getvalue()
