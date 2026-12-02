from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from app.avantio_followup_fetch import _queue, decode_page, parse_followup
from app.followups import (
    followup_kind,
    followup_queue,
    inquiry_state,
    record_id,
    store_followups,
)
from app.models import ImportBatch, ReservationFollowup, ReservationSnapshot

TODAY = date(2026, 12, 2)
MOMENT = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)


def test_record_id_and_kind():
    assert record_id("34980442-130046") == "34980442"
    assert record_id("A155-282b9404-5bca") is None and record_id("L-1") is None
    assert followup_kind("Desestimado - sin seguimiento") == "dismissed"
    assert followup_kind("Para revisar (acción pendiente)") == "pending"
    assert followup_kind("Algo nuevo") == "other"
    assert followup_kind("") is None and followup_kind(None) is None


def test_inquiry_state():
    future, past = date(2026, 12, 20), date(2026, 11, 1)
    assert inquiry_state(future, "Para revisar (acción pendiente)", None, TODAY) == "open"
    assert inquiry_state(future, "Desestimado - sin seguimiento", None, TODAY) == "dismissed"
    assert inquiry_state(past, "Desestimado - sin seguimiento", None, TODAY) == "dismissed"
    assert inquiry_state(past, "Para revisar (acción pendiente)", None, TODAY) == "lapsed"
    # Not read yet: the team's note decides.
    assert inquiry_state(future, None, "quieren planta baja", TODAY) == "open"
    assert inquiry_state(past, None, "06.10.20 DESESTIMADA", TODAY) == "dismissed"
    # A read status wins over the note.
    assert inquiry_state(future, "Para revisar", "DESESTIMADA", TODAY) == "open"


def test_parse_followup():
    page = (
        '<div class="datos derecha" id="bloqueEstadoSeg" style="display:;">'
        '<div class="dataLabelResponsive">Estado seguimiento:</div>'
        '<div class="dataInputResponsive">Para revisar (acci&oacute;n pendiente)</div></div>'
    )
    assert parse_followup(page) == "Para revisar (acción pendiente)"
    assert parse_followup('<div id="bloqueEntrada"></div>') is None


def test_decode_page_handles_latin1():
    body = "Para revisar (acción pendiente)".encode("latin-1")
    assert decode_page(body, "text/html; charset=ISO-8859-1") == "Para revisar (acción pendiente)"
    assert decode_page(body, "text/html") == "Para revisar (acción pendiente)"
    assert decode_page("acción".encode(), "text/html") == "acción"


def test_queue_file_rejects_bad_records(tmp_path):
    path = tmp_path / "q.json"
    path.write_text('{"items": [{"locator": "34980442-130046", "record": "34980442"}]}')
    assert _queue(path) == [{"locator": "34980442-130046", "record": "34980442"}]
    path.write_text('{"items": [{"locator": "x", "record": "1; DROP"}]}')
    with pytest.raises(ValueError):
        _queue(path)


@pytest.fixture
def requests(db):
    batch = ImportBatch(dataset="reservations", source="upload", filename="r.csv",
                        checksum="c", status="valid")
    db.add(batch)
    db.flush()
    rows = [
        # locator, status, start, created
        ("1000001-1", "inquiry", date(2026, 12, 20), date(2026, 11, 30)),  # new, upcoming
        ("1000002-1", "inquiry", date(2025, 5, 1), date(2025, 1, 10)),  # old, never read
        ("1000003-1", "inquiry", date(2027, 1, 10), date(2026, 6, 1)),  # open, read 1 day ago
        ("1000004-1", "inquiry", date(2027, 1, 10), date(2026, 6, 1)),  # open, read 2 h ago
        ("1000005-1", "inquiry", date(2027, 2, 10), date(2026, 6, 1)),  # dismissed 3 days ago
        ("1000006-1", "inquiry", date(2027, 2, 10), date(2026, 6, 1)),  # dismissed 8 days ago
        ("A155-abc-1", "inquiry", date(2026, 12, 20), date(2026, 11, 30)),  # no record id
        ("1000007-1", "paid", date(2026, 12, 20), date(2026, 11, 30)),  # not a request
        ("1000008-1", "inquiry", date(2026, 12, 20), date(2026, 11, 30)),  # page keeps failing
    ]
    for index, (locator, status, start, created) in enumerate(rows):
        db.add(ReservationSnapshot(
            batch_id=batch.id, source_row=index + 3, row_hash="h", locator=locator,
            property_id="P1", status_original=status, status=status, created_on=created,
            start_date=start, end_date=start + timedelta(days=4), nights=4, adults=2,
            children=0, infants=0, display_name="Huesped", portal=None,
            total=0, net=0, tax=0, paid=0, pending=0,
        ))
    db.add_all([
        ReservationFollowup(locator="1000003-1", status="Para revisar",
                            checked_at=MOMENT - timedelta(days=1)),
        ReservationFollowup(locator="1000004-1", status="Para revisar",
                            checked_at=MOMENT - timedelta(hours=2)),
        ReservationFollowup(locator="1000005-1", status="Desestimado",
                            checked_at=MOMENT - timedelta(days=3)),
        ReservationFollowup(locator="1000006-1", status="Desestimado",
                            checked_at=MOMENT - timedelta(days=8)),
        ReservationFollowup(locator="1000008-1", status=None, failures=3,
                            checked_at=MOMENT - timedelta(days=1)),
    ])
    db.commit()
    return db


def test_forward_and_backfill_queues(requests):
    def queue(mode):
        items = followup_queue(requests, mode=mode, limit=50, today=TODAY, moment=MOMENT)
        return [item["locator"] for item in items]

    assert queue("forward") == ["1000001-1", "1000003-1", "1000006-1"]
    assert queue("backfill") == ["1000001-1", "1000002-1"]
    assert followup_queue(requests, mode="forward", limit=1, today=TODAY, moment=MOMENT) == [
        {"locator": "1000001-1", "record": "1000001"}
    ]
    with pytest.raises(ValueError):
        followup_queue(requests, mode="all", limit=5)


def test_store_keeps_last_good_status(requests):
    counts = store_followups(requests, [
        {"locator": "1000001-1", "status": "Para revisar (acción pendiente)"},
        {"locator": "1000003-1", "status": "Desestimado - sin seguimiento"},
        {"locator": "1000004-1", "error": "La ficha no muestra el estado de seguimiento"},
        {"locator": "otro", "status": "x"},
    ], moment=MOMENT)
    assert counts == {"read": 2, "changed": 1, "failed": 1}
    failed = requests.get(ReservationFollowup, "1000004-1")
    assert failed.status == "Para revisar" and failed.failures == 1
    assert requests.get(ReservationFollowup, "otro") is None
    assert requests.get(ReservationFollowup, "1000003-1").status == "Desestimado - sin seguimiento"


def test_reservations_view_shows_followup_of_requests_only(requests):
    from app.planning import reservations_view

    items = {item["locator"]: item for item in reservations_view(requests, limit=100)["items"]}
    assert items["1000003-1"]["followup_status"] == "Para revisar"
    assert items["1000003-1"]["followup_kind"] == "pending"
    assert items["1000003-1"]["followup_checked_at"] is not None
    assert items["1000005-1"]["followup_kind"] == "dismissed"
    # Not read yet, read without a status, or not a request: nothing to show.
    for locator in ("1000001-1", "1000008-1", "1000007-1"):
        assert items[locator]["followup_status"] is None
        assert items[locator]["followup_kind"] is None
        assert items[locator]["followup_checked_at"] is None
