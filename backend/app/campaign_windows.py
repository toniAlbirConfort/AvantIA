"""Free date windows for win-back campaigns.

A campaign offers availability, not discounts: the operator picks the windows to offer,
by hand or from the suggestions (week-long stays, or short breaks around bank holidays
and long weekends), and each guest is shown the ones that suit them
best (their usual months first, then those where their usual apartment is free).

Availability comes from the latest reservation import: an apartment is free in a window
when no blocking reservation (sold, pre-reservation, owner or unavailable) overlaps it.
Garages and inactive apartments never count. Nothing here writes to Avantio.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics import SOLD_STATUSES, is_parking
from app.customers import fold
from app.models import PropertySnapshot, ReservationSnapshot, TariffHoliday
from app.planning import BLOCKING_STATUSES, consolidated_reservations, latest_source_batch

MAX_WINDOWS = 12
MAX_WINDOW_NIGHTS = 60
WINDOWS_PER_GUEST = 3
SUGGESTION_NIGHTS = 7
# Suggested weeks start at least this far ahead, so a guest still has time to book.
SUGGESTION_LEAD_DAYS = 7
# Behind last year's bookings on the same date by at least this share of the week.
PACE_GAP = 0.05
HIGH_DEMAND = 0.6
DEFAULT_ARRIVAL_WEEKDAY = 5  # Saturday
WINDOW_SOURCES = ("manual", "suggested")
SUGGESTION_KINDS = ("weeks", "escapes")
# Short breaks: the minimum stay of the getaway offer, booked closer to arrival.
ESCAPE_NIGHTS = 3
ESCAPE_LEAD_DAYS = 3
ESCAPE_HOLIDAY_SCOPES = ("national", "regional")
WINDOW_LABEL_MAX = 120


class WindowError(ValueError):
    pass


def validate_windows(windows: Iterable[dict]) -> list[dict]:
    """Clean, sort and deduplicate the windows the operator chose."""
    clean: dict[tuple[str, str], dict] = {}
    for item in windows:
        if not isinstance(item, dict):
            raise WindowError("Fechas no válidas")
        try:
            start = date.fromisoformat(str(item.get("start") or ""))
            end = date.fromisoformat(str(item.get("end") or ""))
        except ValueError as exc:
            raise WindowError("Fechas no válidas") from exc
        nights = (end - start).days
        if nights < 1:
            raise WindowError("La salida debe ser posterior a la llegada")
        if nights > MAX_WINDOW_NIGHTS:
            raise WindowError(f"Cada ventana admite {MAX_WINDOW_NIGHTS} noches como máximo")
        source = item.get("source") if item.get("source") in WINDOW_SOURCES else "manual"
        label = str(item.get("label") or "").strip()[:WINDOW_LABEL_MAX]
        key = (start.isoformat(), end.isoformat())
        clean.setdefault(key, {
            "id": f"{key[0]}_{key[1]}", "start": key[0], "end": key[1], "source": source,
            "label": label,
        })
    if len(clean) > MAX_WINDOWS:
        raise WindowError(f"Una campaña admite {MAX_WINDOWS} ventanas de fechas como máximo")
    return [clean[key] for key in sorted(clean)]


def _rentable_units(db: Session) -> dict[str, str]:
    """Active apartments of the latest property import, garages left out: id → name."""
    batch = latest_source_batch(db, "properties")
    if batch is None:
        return {}
    rows = db.execute(
        select(PropertySnapshot.property_id, PropertySnapshot.name, PropertySnapshot.category)
        .where(PropertySnapshot.batch_id == batch.id, PropertySnapshot.active.is_(True))
    ).all()
    return {
        row.property_id: row.name for row in rows if not is_parking(row.category, row.name)
    }


def apartments(db: Session) -> list[dict]:
    """Our apartments, by name, with their bedrooms when known: for the example guest."""
    sizes = property_bedrooms(db)
    return [
        {"id": property_id, "name": name, "bedrooms": sizes.get(property_id)}
        for property_id, name in sorted(_rentable_units(db).items(), key=lambda item: item[1])
    ]


# The bedrooms are in the name of the tariff group: "AVENIDA 3 dormitorios",
# "AVENIDA 2 dorm / Golf II -2112-".
BEDROOMS_RE = re.compile(r"(\d+)\s*(?:dorm|habitac|bedroom)")


def property_bedrooms(db: Session) -> dict[str, int]:
    """Bedrooms of each apartment, read from its tariff group: id → bedrooms. Apartments
    without a group, or a group that does not say it, are left out."""
    from app.tariff_lab import infer_property_groups

    result = {}
    for row in infer_property_groups(db):
        size = group_bedrooms(row["tariff_name"])
        if size:
            result[row["property_id"]] = size
    return result


def group_bedrooms(name: str | None) -> int | None:
    match = BEDROOMS_RE.search(fold(name or ""))
    return int(match.group(1)) if match else None


def guest_bedrooms(guest: dict, bedrooms: dict[str, int] | None = None) -> int | None:
    """Bedrooms of the apartment of the guest's last stay: saved with the audience, or
    looked up when the audience was built before it was kept."""
    if guest.get("bedrooms"):
        return int(guest["bedrooms"])
    own = guest.get("last_property_id") or guest.get("property_id")
    return (bedrooms or {}).get(own) if own else None


def _reservations(db: Session) -> list[ReservationSnapshot]:
    batch = latest_source_batch(db, "reservations")
    return [] if batch is None else list(consolidated_reservations(db, batch).values())


def _blocked(rows: Iterable[ReservationSnapshot], start: date, end: date) -> set[str]:
    return {
        row.property_id for row in rows
        if row.status in BLOCKING_STATUSES and row.start_date < end and row.end_date > start
    }


def window_availability(db: Session, windows: list[dict]) -> dict[str, dict]:
    """For each window, the apartments free for the whole stay: {id: {"free", "units",
    "bedrooms"}}; "bedrooms" (id → bedrooms) is shared by every window."""
    if not windows:
        return {}
    units = _rentable_units(db)
    first = min(date.fromisoformat(item["start"]) for item in windows)
    last = max(date.fromisoformat(item["end"]) for item in windows)
    rows = [
        row for row in _reservations(db)
        if row.property_id in units and row.start_date < last and row.end_date > first
    ]
    result = {}
    bedrooms = property_bedrooms(db)
    for item in windows:
        blocked = _blocked(rows, date.fromisoformat(item["start"]), date.fromisoformat(item["end"]))
        result[item["id"]] = {
            "free": set(units) - blocked, "units": len(units), "bedrooms": bedrooms,
        }
    return result


def _window_months(window: dict) -> set[int]:
    start = date.fromisoformat(window["start"])
    last_night = date.fromisoformat(window["end"]) - timedelta(days=1)
    return {start.month, last_night.month}


def pick_windows(
    windows: list[dict], availability: dict[str, dict] | None, guest: dict,
    limit: int = WINDOWS_PER_GUEST,
) -> list[dict]:
    """The windows to show a guest, in date order, with whether their apartment is free.

    Their usual months come first, then windows where the apartment of their last stay
    (the one the email recalls) is free, then those with an apartment of its size free.
    When that size is known, only windows with one of those apartments free are offered:
    a family that filled a 3-bedroom apartment is not offered dates with only 1-bedroom
    ones left. Windows without any free apartment are never offered. Without availability
    data (a preview outside the database) every window counts as open.
    """
    months = set(guest.get("months") or [])
    if not months and guest.get("last_stay_start"):
        months = {date.fromisoformat(guest["last_stay_start"]).month}
    own = guest.get("last_property_id") or guest.get("property_id")
    ranked = []
    for window in windows:
        info = (availability or {}).get(window["id"])
        if availability is not None and (info is None or not info["free"]):
            continue
        own_free = bool(info and own and own in info["free"])
        sizes = (info or {}).get("bedrooms") or {}
        size = guest_bedrooms(guest, sizes)
        type_free = own_free or bool(
            size and any(sizes.get(unit) == size for unit in (info or {}).get("free", ()))
        )
        if info is not None and size and not type_free:
            continue
        month_match = bool(months & _window_months(window))
        ranked.append(((not month_match, not own_free, not type_free, window["start"]), {
            **window, "own_free": own_free, "month_match": month_match,
            "type_free": type_free, "bedrooms": size if type_free else None,
        }))
    ranked.sort(key=lambda item: item[0])
    chosen = [item for _, item in ranked[:limit]]
    return sorted(chosen, key=lambda item: item["start"])


def _arrival_weekday(rows: list[ReservationSnapshot], today: date) -> int:
    counts = Counter(
        row.start_date.weekday() for row in rows
        if row.status in SOLD_STATUSES and today.year - 3 <= row.start_date.year <= today.year
    )
    return counts.most_common(1)[0][0] if counts else DEFAULT_ARRIVAL_WEEKDAY


def _sold_nights(
    rows: list[ReservationSnapshot], start: date, end: date, cutoff: date | None = None
) -> int:
    nights = 0
    for row in rows:
        if row.status not in SOLD_STATUSES or row.start_date >= end or row.end_date <= start:
            continue
        if cutoff is not None and (row.created_on is None or row.created_on > cutoff):
            continue
        nights += (min(row.end_date, end) - max(row.start_date, start)).days
    return nights


def season_bounds(
    target_year: int, month_from: int | None, month_to: int | None
) -> tuple[date, date]:
    """First day and the day after the last of the campaign's months in the target year.

    A range that wraps over the new year (December-January) is one season: December of
    the target year to January of the next, as in app.retention.season_year.
    """
    if not month_from or not month_to:
        return date(target_year, 1, 1), date(target_year + 1, 1, 1)
    last_year = target_year + 1 if month_from > month_to else target_year
    end = date(last_year + 1, 1, 1) if month_to == 12 else date(last_year, month_to + 1, 1)
    return date(target_year, month_from, 1), end


def _holidays(db: Session, first: date, last: date) -> dict[date, list[str]]:
    """National and Valencian holidays between two dates: the ones travellers plan around."""
    rows = db.execute(
        select(TariffHoliday.holiday_date, TariffHoliday.name)
        .where(
            TariffHoliday.holiday_date >= first, TariffHoliday.holiday_date <= last,
            TariffHoliday.scope.in_(ESCAPE_HOLIDAY_SCOPES),
        )
        .order_by(TariffHoliday.holiday_date, TariffHoliday.scope, TariffHoliday.name)
    ).all()
    names: dict[date, list[str]] = {}
    for row in rows:
        names.setdefault(row.holiday_date, [])
        if row.name not in names[row.holiday_date]:
            names[row.holiday_date].append(row.name)
    return names


def escape_candidates(holidays: dict[date, list[str]], first: date, end: date) -> list[dict]:
    """Short breaks starting between ``first`` and ``end``: holiday weekends and long weekends.

    A holiday joins the weekend next to it, and a single working day between the two
    becomes a bridge ("puente"). The guest arrives the evening before the first day off and
    leaves on the last one; a break shorter than ESCAPE_NIGHTS starts earlier, so a lone
    midweek holiday still gets its eve (Reyes: 3 to 6 January). Every Thursday also
    gives a long weekend, Thursday to Sunday, unless it overlaps a holiday break.
    """

    def off(day: date) -> bool:
        return day.weekday() >= 5 or day in holidays

    one = timedelta(days=1)
    breaks: dict[tuple[date, date], list[str]] = {}
    for holiday in sorted(holidays):
        lo = hi = holiday
        for _ in range(2):  # Join the weekend, then a one-day bridge and what lies past it.
            while off(lo - one):
                lo -= one
            while off(hi + one):
                hi += one
            if off(lo - 2 * one):
                lo -= one
            if off(hi + 2 * one):
                hi += one
        arrival, departure = lo - one, hi
        if (departure - arrival).days < ESCAPE_NIGHTS:
            arrival = departure - ESCAPE_NIGHTS * one
        names = breaks.setdefault((arrival, departure), [])
        names += [name for name in holidays[holiday] if name not in names]
    items = [
        {"start": a, "end": b, "kind": "holiday", "label": " · ".join(names)}
        for (a, b), names in breaks.items()
    ]
    holiday_breaks = list(items)
    thursday = first + timedelta(days=(3 - first.weekday()) % 7)
    while thursday < end:
        sunday = thursday + ESCAPE_NIGHTS * one
        if not any(item["start"] < sunday and item["end"] > thursday for item in holiday_breaks):
            items.append({
                "start": thursday, "end": sunday, "kind": "long_weekend",
                "label": "Fin de semana largo",
            })
        thursday += 7 * one
    return sorted(
        (item for item in items if first <= item["start"] < end),
        key=lambda item: (item["start"], item["end"]),
    )


def suggest_windows(
    db: Session, target_year: int, *, month_from: int | None = None,
    month_to: int | None = None, kind: str = "weeks", today: date | None = None,
) -> dict:
    """Windows of the campaign's months with free apartments, flagging the ones to push.

    ``weeks`` gives week-long stays starting on the most common arrival weekday;
    ``escapes`` gives short breaks (see escape_candidates). A window is suggested when it
    is behind the bookings the same dates had one year earlier on this date, or when it
    usually fills up (high demand last year) and still has room.
    """
    if kind not in SUGGESTION_KINDS:
        raise WindowError("Tipo de sugerencia no reconocido")
    today = today or date.today()
    units = _rentable_units(db)
    rows = [row for row in _reservations(db) if row.property_id in units]
    weekday = _arrival_weekday(rows, today)
    first, end = season_bounds(target_year, month_from, month_to)
    if kind == "weeks":
        candidates = []
        start = first + timedelta(days=(weekday - first.weekday()) % 7)
        while start < end:
            candidates.append({
                "start": start, "end": start + timedelta(days=SUGGESTION_NIGHTS),
                "kind": "week", "label": "",
            })
            start += timedelta(days=SUGGESTION_NIGHTS)
        earliest = today + timedelta(days=SUGGESTION_LEAD_DAYS)
    else:
        holidays = _holidays(db, first - timedelta(days=7), end + timedelta(days=7))
        candidates = escape_candidates(holidays, first, end)
        earliest = today + timedelta(days=ESCAPE_LEAD_DAYS)
    weeks = []
    for item in candidates:
        start, stop = item["start"], item["end"]
        nights = (stop - start).days
        capacity = len(units) * nights
        if start < earliest or not capacity:
            continue
        free = len(units) - len(_blocked(rows, start, stop))
        if not free:
            continue
        previous_start = start - timedelta(days=364)  # Same weekday one year earlier.
        previous_end = previous_start + timedelta(days=nights)
        occupancy = round(_sold_nights(rows, start, stop) / capacity, 3)
        same_date = round(
            _sold_nights(rows, previous_start, previous_end, today - timedelta(days=364))
            / capacity, 3,
        )
        final = round(_sold_nights(rows, previous_start, previous_end) / capacity, 3)
        reasons = []
        if occupancy < same_date - PACE_GAP:
            reasons.append("Va por detrás de las reservas del año pasado a estas fechas")
        if final >= HIGH_DEMAND:
            reasons.append("Fechas muy demandadas el año pasado y aún con sitio")
        weeks.append({
            "start": start.isoformat(), "end": stop.isoformat(), "nights": nights,
            "kind": item["kind"], "label": item["label"],
            "free_units": free, "units": len(units),
            "occupancy": occupancy, "last_year_same_date": same_date,
            "last_year_final": final, "suggested": bool(reasons), "reasons": reasons,
        })
    return {
        "target_year": target_year, "as_of": today.isoformat(), "kind": kind,
        "period": {"start": first.isoformat(), "end": end.isoformat()},
        "arrival_weekday": weekday, "units": len(units), "weeks": weeks,
    }
