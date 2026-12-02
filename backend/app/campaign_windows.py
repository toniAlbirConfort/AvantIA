"""Free date windows for win-back campaigns.

A campaign offers availability, not discounts: the operator picks the windows to offer,
by hand or from the suggested weeks, and each guest is shown the ones that suit them
best (their usual months first, then those where their usual apartment is free).

Availability comes from the latest reservation import: an apartment is free in a window
when no blocking reservation (sold, pre-reservation, owner or unavailable) overlaps it.
Garages and inactive apartments never count. Nothing here writes to Avantio.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics import SOLD_STATUSES, is_parking
from app.models import PropertySnapshot, ReservationSnapshot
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
        key = (start.isoformat(), end.isoformat())
        clean.setdefault(key, {
            "id": f"{key[0]}_{key[1]}", "start": key[0], "end": key[1], "source": source,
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


def _reservations(db: Session) -> list[ReservationSnapshot]:
    batch = latest_source_batch(db, "reservations")
    return [] if batch is None else list(consolidated_reservations(db, batch).values())


def _blocked(rows: Iterable[ReservationSnapshot], start: date, end: date) -> set[str]:
    return {
        row.property_id for row in rows
        if row.status in BLOCKING_STATUSES and row.start_date < end and row.end_date > start
    }


def window_availability(db: Session, windows: list[dict]) -> dict[str, dict]:
    """For each window, the apartments free for the whole stay: {id: {"free", "units"}}."""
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
    for item in windows:
        blocked = _blocked(rows, date.fromisoformat(item["start"]), date.fromisoformat(item["end"]))
        result[item["id"]] = {"free": set(units) - blocked, "units": len(units)}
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
    (the one the email recalls) is free.
    Windows without any free apartment are never offered. Without availability data
    (a preview outside the database) every window counts as open.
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
        month_match = bool(months & _window_months(window))
        ranked.append(((not month_match, not own_free, window["start"]), {
            **window, "own_free": own_free, "month_match": month_match,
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


def suggest_windows(
    db: Session, target_year: int, *, months: set[int] | None = None,
    today: date | None = None,
) -> dict:
    """Weeks of the target year that still have free apartments, flagging the ones to push.

    Weeks start on the most common arrival weekday. A week is suggested when it has free
    apartments and is behind the bookings the same week had one year earlier on this
    date, or when it usually fills up (high demand last year) and still has room.
    """
    today = today or date.today()
    units = _rentable_units(db)
    rows = [row for row in _reservations(db) if row.property_id in units]
    weekday = _arrival_weekday(rows, today)
    capacity = len(units) * SUGGESTION_NIGHTS
    start = date(target_year, 1, 1)
    start += timedelta(days=(weekday - start.weekday()) % 7)
    earliest = today + timedelta(days=SUGGESTION_LEAD_DAYS)
    weeks = []
    while start.year == target_year:
        end = start + timedelta(days=SUGGESTION_NIGHTS)
        if start >= earliest and (not months or start.month in months) and capacity:
            free = len(units) - len(_blocked(rows, start, end))
            previous_start = start - timedelta(days=364)  # Same weekday one year earlier.
            previous_end = previous_start + timedelta(days=SUGGESTION_NIGHTS)
            occupancy = round(_sold_nights(rows, start, end) / capacity, 3)
            same_date = round(
                _sold_nights(rows, previous_start, previous_end, today - timedelta(days=364))
                / capacity, 3,
            )
            final = round(_sold_nights(rows, previous_start, previous_end) / capacity, 3)
            reasons = []
            if free and occupancy < same_date - PACE_GAP:
                reasons.append("Va por detrás de las reservas del año pasado a estas fechas")
            if free and final >= HIGH_DEMAND:
                reasons.append("Semana muy demandada el año pasado y aún con sitio")
            if free:
                weeks.append({
                    "start": start.isoformat(), "end": end.isoformat(),
                    "nights": SUGGESTION_NIGHTS, "free_units": free, "units": len(units),
                    "occupancy": occupancy, "last_year_same_date": same_date,
                    "last_year_final": final, "suggested": bool(reasons), "reasons": reasons,
                })
        start = end
    return {
        "target_year": target_year, "as_of": today.isoformat(),
        "arrival_weekday": weekday, "units": len(units), "weeks": weeks,
    }
