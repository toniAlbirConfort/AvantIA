"""Follow-up status ("Estado seguimiento") of Avantio information requests.

The CSV export does not carry it, so the server reads it from each request's detail page
with the dedicated Chrome (app.avantio_followup_fetch, read only) and the worker stores it
in ``reservation_followups``. This module decides which requests to read next and stores
what came back:

- ``forward``: requests created lately or for dates still to come. Those still open are
  read again every day and dismissed ones every week, because the team updates them.
- ``backfill``: requests never read, newest first, to complete the history at night.

A request whose page failed three times in a row rests for a week before trying again.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.customers import fold
from app.models import ReservationFollowup, now
from app.planning import consolidated_reservations, latest_source_batch

MODES = ("forward", "backfill")
MAX_ITEMS = 1000
# The detail page is addressed by Avantio's record id, the first part of the locator
# ("34980442-130046"). Locators of other shapes (portal ids) have no page we can build.
RECORD_LOCATOR = re.compile(r"(\d{4,12})-\d+")
RECENT_DAYS = 30
OPEN_RECHECK = timedelta(hours=20)
DISMISSED_RECHECK = timedelta(days=7)
FAILURE_LIMIT = 3
FAILURE_REST = timedelta(days=7)
# Without a stored status, the team's own note in "Mis comentarios" still tells a
# dismissed request ("06.10.20 DESESTIMADA", "Desestimado por precio").
DISMISSED_NOTE = re.compile(r"desestim", re.IGNORECASE)


def record_id(locator: str) -> str | None:
    match = RECORD_LOCATOR.fullmatch(locator or "")
    return match.group(1) if match else None


def followup_kind(status: str | None) -> str | None:
    """``dismissed``, ``pending`` or ``other`` for a stored status; None when unknown."""
    if status is None:
        return None
    text = fold(status)
    if not text:
        return None
    if "desestim" in text:
        return "dismissed"
    if "revisar" in text or "pendiente" in text:
        return "pending"
    return "other"


def inquiry_state(
    start_date: date, status: str | None, comment: str | None, today: date
) -> str:
    """``dismissed``, ``open`` or ``lapsed`` for an information request.

    A dismissed status closes the request whatever its dates. Requests not read yet fall
    back to the team's note in the comments ("DESESTIMADA"). Any other request is open
    while its dates are still to come, and lapsed once they are reached.
    """
    kind = followup_kind(status)
    if kind == "dismissed" or (kind is None and DISMISSED_NOTE.search(comment or "")):
        return "dismissed"
    return "open" if start_date >= today else "lapsed"


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def followup_queue(
    db: Session, *, mode: str, limit: int, today: date | None = None,
    moment: datetime | None = None,
) -> list[dict]:
    if mode not in MODES:
        raise ValueError("Modo de lectura no reconocido.")
    if limit < 1 or limit > MAX_ITEMS:
        raise ValueError(f"El límite debe estar entre 1 y {MAX_ITEMS}.")
    batch = latest_source_batch(db, "reservations")
    if batch is None:
        return []
    today = today or date.today()
    moment = _utc(moment or now())
    stored = {item.locator: item for item in db.scalars(select(ReservationFollowup))}
    recent = today - timedelta(days=RECENT_DAYS)

    ranked: list[tuple[tuple, dict]] = []
    for row in consolidated_reservations(db, batch).values():
        if row.status != "inquiry":
            continue
        record = record_id(row.locator)
        if record is None:
            continue
        known = stored.get(row.locator)
        if known is not None and known.failures >= FAILURE_LIMIT:
            if moment - _utc(known.checked_at) < FAILURE_REST:
                continue
        created = row.created_on or date.min
        upcoming = row.start_date >= today
        if mode == "backfill":
            if known is not None:
                continue
            priority = 0
        elif known is None:
            if not (upcoming or created >= recent):
                continue
            priority = 0
        else:
            if not upcoming:
                continue
            age = moment - _utc(known.checked_at)
            dismissed = followup_kind(known.status) == "dismissed"
            if age < (DISMISSED_RECHECK if dismissed else OPEN_RECHECK):
                continue
            priority = 2 if dismissed else 1
        ranked.append((
            (priority, -created.toordinal(), row.locator),
            {"locator": row.locator, "record": record},
        ))
    ranked.sort(key=lambda pair: pair[0])
    return [item for _, item in ranked[:limit]]


def store_followups(
    db: Session, results: list[dict], *, moment: datetime | None = None
) -> dict:
    """Save one read per request. A failed read keeps the last good status."""
    moment = moment or now()
    counts = {"read": 0, "changed": 0, "failed": 0}
    for result in results:
        locator = str(result.get("locator") or "")[:150]
        if record_id(locator) is None:
            continue
        status = result.get("status")
        item = db.get(ReservationFollowup, locator)
        if item is None:
            item = ReservationFollowup(locator=locator, failures=0)
            db.add(item)
        item.checked_at = moment
        if isinstance(status, str):
            status = " ".join(status.split())[:120]
            if item.status != status:
                if item.status is not None:
                    counts["changed"] += 1
                item.changed_at = moment
            item.status = status
            item.failures = 0
            item.last_error = None
            counts["read"] += 1
        else:
            item.failures = (item.failures or 0) + 1
            item.last_error = str(result.get("error") or "Lectura fallida")[:200]
            counts["failed"] += 1
    db.commit()
    return counts


def followups_for(db: Session, locators: set[str]) -> dict[str, str | None]:
    if not locators:
        return {}
    rows = db.execute(
        select(ReservationFollowup.locator, ReservationFollowup.status)
        .where(ReservationFollowup.locator.in_(locators))
    )
    return dict(rows.all())
