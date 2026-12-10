from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.auth import hasher
from app.config import get_settings
from app.db import get_db
from app.main import app
from app.models import (
    AuditEvent,
    Customer,
    ImportBatch,
    ReservationDetail,
    ReservationFollowup,
    ReservationSnapshot,
    User,
)
from app.retention import retention_csv, retention_view

TARGET = 2026


def add_customer(db, avantio_id, first, last, **extra):
    db.add(Customer(
        avantio_id=avantio_id, batch_id=1, source_row=3, row_hash="h",
        display_name=f"{first} {last}", sort_name=f"{first} {last}".lower(),
        search_text="", first_name=first, last_name=last, **extra,
    ))


def stays(db, *rows):
    batch = ImportBatch(dataset="reservations", source="upload", filename="r.csv",
                        checksum=f"c{db.query(ImportBatch).count()}", status="valid")
    db.add(batch)
    db.flush()
    for index, (name, start, status, portal, *created) in enumerate(rows):
        db.add(ReservationSnapshot(
            batch_id=batch.id, source_row=index + 3, row_hash="h", locator=f"L-{index}",
            property_id="P1", status_original=status, status=status,
            created_on=created[0] if created else date(start.year, 1, 10),
            start_date=start, end_date=date(start.year, start.month, start.day + 4), nights=4,
            adults=2, children=0, infants=0, display_name=name, portal=portal,
            total=400, net=360, tax=40, paid=400, pending=0,
        ))
    db.commit()


@pytest.fixture
def data(db):
    customers = ImportBatch(dataset="customers", source="upload", filename="c.csv",
                            checksum="cust", status="valid")
    db.add(customers)
    db.flush()
    add_customer(db, "1", "Ana", "García", email="ana@example.test", email_opt_in=True)
    add_customer(db, "2", "Luis", "Pérez", phone="+34 600000002", email_opt_in=False)
    add_customer(db, "3", "Mar", "Sol", email="mar1@example.test")
    add_customer(db, "4", "Mar", "Sol", email="mar2@example.test")
    stays(
        db,
        # Ana: two past stays, nothing this year -> to win back, linked to one customer.
        ("ANA GARCÍA", date(2023, 7, 1), "paid", "Albir Confort"),
        ("Ana Garcia", date(2025, 8, 1), "confirmed", "Albir Confort"),
        # Luis: stayed in 2024 and already has a pre-reservation for this summer.
        ("Luis Pérez", date(2024, 7, 1), "paid", "Booking.com"),
        ("Luis Pérez", date(TARGET, 7, 1), "pre_reservation", "Booking.com"),
        # Mar Sol: two customers share the name -> ambiguous link.
        ("Mar Sol", date(2024, 9, 1), "paid", "Airbnb"),
        # Eva: booked in January for a 2027 stay -> already returning.
        ("Eva Ruiz", date(2025, 5, 1), "paid", "Albir Confort"),
        ("Eva Ruiz", date(2027, 5, 1), "confirmed", "Albir Confort", date(TARGET, 1, 5)),
        # Cancelled and too-old stays never count.
        ("Pablo Cancelado", date(2025, 6, 1), "cancelled", "Albir Confort"),
        ("Rosa Antigua", date(2021, 6, 1), "paid", "Albir Confort"),
        # Cancelling a 2026 stay does not make a guest "returning".
        ("Toni Vuelve", date(2025, 3, 1), "paid", "Expedia"),
        ("Toni Vuelve", date(TARGET, 3, 1), "cancelled", "Expedia"),
        ("No disponible", date(2025, 3, 1), "paid", None),
    )
    return db


def test_lists_past_guests_without_a_booking_this_year(data):
    result = retention_view(data, target_year=TARGET)
    assert result["base_years"] == [2023, 2024, 2025]
    by_name = {item["key"]: item for item in result["items"]}
    assert set(by_name) == {"ana garcia", "mar sol", "toni vuelve"}

    ana = by_name["ana garcia"]
    assert ana["stays"] == 2 and ana["years"] == [2023, 2025] and ana["nights"] == 8
    assert ana["match"] == "exact" and ana["email"] == "ana@example.test"
    assert ana["channel"] == "Directo" and ana["last_stay_start"] == date(2025, 8, 1)
    assert [(stay["start_date"], stay["status"], stay["nights"]) for stay in ana["history"]] == [
        (date(2025, 8, 1), "confirmed", 4), (date(2023, 7, 1), "paid", 4),
    ]
    assert ana["history"][0]["guests"] == 2 and ana["history"][0]["channel"] == "Directo"
    assert result["items"][0]["key"] == "ana garcia"  # most stays first

    assert by_name["mar sol"]["match"] == "ambiguous"
    assert by_name["mar sol"]["candidates"] == 2 and by_name["mar sol"]["email"] is None
    assert by_name["toni vuelve"]["match"] == "none"
    assert result["summary"] == {
        "guests": 3, "linked": 1, "with_email": 1, "opt_in": 1, "open_inquiries": 0,
        "dismissed_inquiries": 0, "lapsed_inquiries": 0, "owner_cancelled": 0,
        "household": 0, "season_records": 0,
    }


def test_filters(data):
    def keys(**filters):
        result = retention_view(data, target_year=TARGET, **filters)
        return [item["key"] for item in result["items"]]

    assert keys(min_stays=2) == ["ana garcia"]
    assert keys(channel="Airbnb") == ["mar sol"]
    assert keys(contact="email") == ["ana garcia"]
    assert keys(contact="opt_in") == ["ana garcia"]
    assert keys(q="vuelve") == ["toni vuelve"]
    assert keys(base_years=[2021]) == ["rosa antigua"]
    with pytest.raises(ValueError):
        retention_view(data, target_year=TARGET, base_years=[TARGET])
    with pytest.raises(ValueError):
        retention_view(data, target_year=TARGET, channel="Fax")


def test_without_reservations(db):
    result = retention_view(db, target_year=TARGET)
    assert result["has_snapshot"] is False and result["items"] == []


def test_csv_is_excel_friendly(data):
    items = retention_view(data, target_year=TARGET, contact="email")["items"]
    content = retention_csv(items)
    assert content.startswith("﻿Huésped;Años;Estancias")
    assert "Ana Garcia;2023, 2025;2;8;800,00;01/08/2025;" in content
    assert content.rstrip().endswith(";ana@example.test;;;;Sí;")


def test_api_and_audited_export(data, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "app_secret", "unit-test-secret-with-more-than-32-characters")
    data.add(User(username="operator", password_hash=hasher.hash("very-long-test-password"),
                  role="operator"))
    data.commit()
    app.dependency_overrides[get_db] = lambda: data
    try:
        with TestClient(app) as client:
            token = client.post("/api/login", json={
                "username": "operator", "password": "very-long-test-password",
            }).json()["token"]
            headers = {"Authorization": f"Bearer {token}"}
            response = client.get(
                f"/api/customers/retention?target_year={TARGET}&base_years=2024&base_years=2025",
                headers=headers,
            )
            assert response.status_code == 200
            # Ties on stays and amount: the most recent stay first.
            assert [item["key"] for item in response.json()["items"]] == [
                "ana garcia", "toni vuelve", "mar sol",
            ]
            bad = client.get(f"/api/customers/retention?target_year={TARGET}&base_years={TARGET}",
                             headers=headers)
            assert bad.status_code == 400
            export = client.get(
                f"/api/customers/retention.csv?target_year={TARGET}", headers=headers
            )
            assert export.status_code == 200
            assert "clientes-a-recuperar-2026.csv" in export.headers["content-disposition"]
            assert client.get("/api/customers/retention", headers={}).status_code == 401
    finally:
        app.dependency_overrides.clear()
    event = data.scalar(
        select(AuditEvent).where(AuditEvent.action == "customers.retention_exported")
    )
    assert event is not None and event.detail["rows"] == 3


def test_future_target_year_and_years_with_data(data):
    result = retention_view(data, target_year=2027, base_years=[2025, 2026])
    # Eva already booked 2027; a 2026 pre-reservation is not a stay yet.
    assert [item["key"] for item in result["items"]] == ["ana garcia", "toni vuelve"]
    assert result["years_available"] == [
        {"year": 2021, "reservations": 1}, {"year": 2023, "reservations": 1},
        {"year": 2024, "reservations": 2}, {"year": 2025, "reservations": 3},
        {"year": 2026, "reservations": 1}, {"year": 2027, "reservations": 1},
    ]


def test_month_range(data):
    from app.retention import month_span

    assert month_span(None, None) is None
    assert month_span(12, 2) == {12, 1, 2}
    with pytest.raises(ValueError):
        month_span(7, None)

    def keys(**filters):
        result = retention_view(data, target_year=TARGET, **filters)
        return [item["key"] for item in result["items"]]

    # July: Ana came in July 2023; Luis came in July 2024 but already booked July 2026.
    assert keys(month_from=7, month_to=7) == ["ana garcia"]
    assert keys(month_from=8, month_to=9) == ["ana garcia", "mar sol"]
    # Booking 2027 during 2026 counts for the whole year, not for May 2026.
    assert keys(month_from=5, month_to=5) == ["eva ruiz"]

    # Mar Sol booked February 2026: still missing September, and the row says so.
    batch = data.scalar(select(ImportBatch.id).where(ImportBatch.dataset == "reservations"))
    data.add(ReservationSnapshot(
        batch_id=batch, source_row=99, row_hash="h", locator="MAR-2026", property_id="P1",
        status_original="Confirmada", status="confirmed", created_on=date(TARGET, 1, 3),
        start_date=date(TARGET, 2, 1), end_date=date(TARGET, 2, 5), nights=4, adults=2,
        children=0, infants=0, display_name="Mar Sol", portal="Airbnb",
        total=400, net=360, tax=40, paid=400, pending=0,
    ))
    data.commit()
    result = retention_view(data, target_year=TARGET, month_from=9, month_to=9)
    mar = next(item for item in result["items"] if item["key"] == "mar sol")
    assert [booking["locator"] for booking in mar["target_bookings"]] == ["MAR-2026"]
    assert result["months"] == [9, 9]
    assert "mar sol" not in keys()  # for the whole year she is already back


def test_joins_records_of_the_same_guest(db):
    db.add(ImportBatch(dataset="customers", source="upload", filename="c.csv",
                       checksum="cust", status="valid"))
    db.flush()
    # The same guest three times: twice by hand (same DNI) and once from Booking, whose
    # record shares the phone, written differently, and a shorter form of the name.
    add_customer(db, "10", "MARIA TERESA", "PRUEBA LOPEZ", document_number="12345678Z",
                 email="teresa@example.test", phone="600123456", email_opt_in=True)
    add_customer(db, "11", "Maria Teresa", "Prueba Lopez", document_number="12345678-z",
                 email="teresa@example.test", phone="+34 600123456")
    add_customer(db, "12", "Teresa", "Prueba Lopez", email="t.000001@guest.booking.com",
                 phone="+34 600 12 34 56", email_opt_in=False)
    # A relative on the same home phone is someone else.
    add_customer(db, "13", "Juan", "Prueba Lopez", phone="0034600123456")
    # Same name and phone, different DNI: two people.
    add_customer(db, "20", "Mar", "Sol", document_number="11111111A", phone="600111222")
    add_customer(db, "21", "Mar", "Sol", document_number="22222222B", phone="600111222")
    stays(
        db,
        ("Maria Teresa Prueba Lopez", date(2025, 8, 20), "paid", "Albir Confort"),
        ("Juan Prueba Lopez", date(2025, 7, 1), "paid", "Albir Confort"),
        ("Mar Sol", date(2025, 7, 1), "paid", "Albir Confort"),
    )

    by_name = {item["key"]: item for item in retention_view(db, target_year=TARGET)["items"]}
    teresa = by_name["maria teresa prueba lopez"]
    assert (teresa["match"], teresa["candidates"], teresa["records"]) == ("exact", 1, 3)
    # Contact from the fullest record (newest on a tie), not the Booking relay address.
    assert teresa["email"] == "teresa@example.test" and teresa["avantio_id"] == "11"
    assert teresa["email_opt_in"] is True

    juan = by_name["juan prueba lopez"]
    assert (juan["match"], juan["records"], juan["avantio_id"]) == ("exact", 1, "13")

    mar = by_name["mar sol"]
    assert (mar["match"], mar["candidates"], mar["records"]) == ("ambiguous", 2, 2)


def test_refused_consent_wins_for_the_same_email(db):
    db.add(ImportBatch(dataset="customers", source="upload", filename="c.csv",
                       checksum="cust", status="valid"))
    db.flush()
    add_customer(db, "1", "Ana", "García", document_number="X1234567L",
                 email="ana@example.test", email_opt_in=True)
    add_customer(db, "2", "Ana", "García", document_number="X1234567L",
                 email="ANA@example.test", email_opt_in=False)
    stays(db, ("Ana García", date(2025, 7, 1), "paid", "Albir Confort"))
    ana = retention_view(db, target_year=TARGET)["items"][0]
    assert ana["match"] == "exact" and ana["records"] == 2
    assert ana["email_opt_in"] is False


TODAY = date(TARGET, 12, 2)


@pytest.fixture
def asked(db):
    stays(
        db,
        # Carol asked for Christmas; the team dismissed it (they went elsewhere).
        ("Carol Hadley", date(2025, 12, 20), "paid", "Albir Confort"),
        ("Carol Hadley", date(TARGET, 12, 23), "inquiry", "Albir Confort", date(TARGET, 9, 15)),
        # Geirid's request is still being worked on -> not one to win back.
        ("Geirid Haugli", date(2024, 6, 1), "paid", "Albir Confort"),
        ("Geirid Haugli", date(TARGET, 12, 20), "inquiry", "Albir Confort", date(TARGET, 11, 30)),
        # Hugo's request was not read yet and has no note -> treated as open.
        ("Hugo Lago", date(2025, 6, 1), "paid", "Albir Confort"),
        ("Hugo Lago", date(TARGET, 12, 22), "inquiry", "Albir Confort", date(TARGET, 11, 1)),
        # Iris was not read yet but the team noted it as dismissed.
        ("Iris Mar", date(2025, 6, 1), "paid", "Albir Confort"),
        ("Iris Mar", date(TARGET, 12, 24), "inquiry", "Albir Confort", date(TARGET, 11, 1)),
        # Jon asked for dates already gone: a lost lead whatever its status.
        ("Jon Gil", date(2025, 6, 1), "paid", "Albir Confort"),
        ("Jon Gil", date(TARGET, 3, 1), "inquiry", "Albir Confort", date(TARGET, 2, 1)),
        # Kai asked this year for next year and it is still open.
        ("Kai Sol", date(2025, 6, 1), "paid", "Albir Confort"),
        ("Kai Sol", date(TARGET + 1, 5, 1), "inquiry", "Albir Confort", date(TARGET, 10, 1)),
    )
    db.add_all([
        ReservationFollowup(locator="L-1", status="Desestimado - sin seguimiento"),
        ReservationFollowup(locator="L-3", status="Para revisar (acción pendiente)"),
        ReservationFollowup(locator="L-9", status="Para revisar (acción pendiente)"),
        ReservationFollowup(locator="L-11", status="Para revisar (acción pendiente)"),
        ReservationDetail(locator="L-1", comments="AL FINAL SE VAN A CALPE. EP"),
        ReservationDetail(locator="L-7", comments="15.11 DESESTIMADA sin respuesta"),
    ])
    db.commit()
    return db


def test_information_requests_this_year(asked):
    result = retention_view(asked, target_year=TARGET, today=TODAY)
    # Whoever asked for information for this year is no one to win back, whatever its status.
    assert result["items"] == []
    summary = result["summary"]
    assert summary["open_inquiries"] == 3  # Geirid, Hugo, Kai
    assert summary["dismissed_inquiries"] == 2  # Carol by status, Iris by note
    assert summary["lapsed_inquiries"] == 1  # Jon: March dates gone, never dismissed

    # A request only counts for its arrival year: Carol's December 2026 stay (ending in
    # January 2027) no longer hides her in 2027.
    later = retention_view(asked, target_year=TARGET + 1, today=TODAY)
    assert "carol hadley" in {item["key"] for item in later["items"]}


def test_declined_requests_and_owner_cancellations_hide_the_guest(db):
    stays(
        db,
        # Lea's request was declined in Avantio itself ("Petición desestimada").
        ("Lea Mora", date(2025, 6, 1), "paid", "Albir Confort"),
        ("Lea Mora", date(TARGET, 7, 1), "dismissed", "Albir Confort"),
        # The owner cancelled Max's stay this year.
        ("Max Roig", date(2024, 6, 1), "paid", "Albir Confort"),
        ("Max Roig", date(TARGET, 8, 1), "owner_cancelled", "Albir Confort"),
        # Noa asked this year for next year and the team declined it.
        ("Noa Vidal", date(2025, 6, 1), "paid", "Albir Confort"),
        ("Noa Vidal", date(TARGET + 1, 5, 1), "dismissed", "Albir Confort", date(TARGET, 10, 1)),
        # Olga cancelled herself: still one to win back.
        ("Olga Sanz", date(2025, 6, 1), "paid", "Albir Confort"),
        ("Olga Sanz", date(TARGET, 7, 1), "cancelled", "Albir Confort"),
    )
    result = retention_view(db, target_year=TARGET, today=TODAY)
    assert [item["key"] for item in result["items"]] == ["olga sanz"]
    assert result["summary"]["dismissed_inquiries"] == 2  # Lea and Noa
    assert result["summary"]["owner_cancelled"] == 1  # Max

    # With a month range they only count for those months: in June both are back on the list.
    june = retention_view(db, target_year=TARGET, today=TODAY, month_from=6, month_to=6)
    assert {"lea mora", "max roig"} <= {item["key"] for item in june["items"]}
    assert june["summary"]["dismissed_inquiries"] == 0 and june["summary"]["owner_cancelled"] == 0

    # The next year only sees its own records.
    later = retention_view(db, target_year=TARGET + 1, today=TODAY)
    assert {"lea mora", "max roig"} <= {item["key"] for item in later["items"]}
    assert "noa vidal" not in {item["key"] for item in later["items"]}


def test_a_household_books_under_any_of_its_names(db):
    stays(
        db,
        # Ana's partner booked this year with the couple's email.
        ("Ana Ruiz", date(2025, 6, 1), "paid", "Albir Confort"),  # L-0
        ("Pedro Gil", date(TARGET, 7, 1), "confirmed", "Albir Confort"),  # L-1
        # Jo's daughter asked for this year from the same customer record.
        ("Jo Lund", date(2024, 6, 1), "paid", "Albir Confort"),  # L-2
        ("Kim Lund", date(TARGET, 9, 1), "inquiry", "Albir Confort", date(TARGET, 8, 1)),  # L-3
        # A group organiser's email joins nobody: four names used it.
        ("Bea Uno", date(2025, 6, 1), "paid", "Albir Confort"),  # L-4
        ("Carl Dos", date(2025, 6, 1), "paid", "Albir Confort"),  # L-5
        ("Dan Tres", date(2025, 6, 1), "paid", "Albir Confort"),  # L-6
        ("Fin Cinco", date(TARGET, 6, 1), "paid", "Albir Confort"),  # L-7
        # Booking relays every reservation through its own addresses.
        ("Hal Berg", date(2025, 6, 1), "paid", "Booking.com"),  # L-8
        ("Ivo Berg", date(TARGET, 6, 1), "paid", "Booking.com"),  # L-9
        # Lia's partner only cancelled: she is still one to win back.
        ("Lia Mas", date(2025, 6, 1), "paid", "Albir Confort"),  # L-10
        ("Max Mas", date(TARGET, 6, 1), "cancelled", "Albir Confort"),  # L-11
    )
    email = {0: "casa@example.test", 1: "casa@example.test", 4: "grupo@example.test",
             5: "grupo@example.test", 6: "grupo@example.test", 7: "grupo@example.test",
             8: "hal.123@guest.booking.com", 9: "hal.123@guest.booking.com",
             10: "mas@example.test", 11: "mas@example.test"}
    db.add_all([
        ReservationDetail(locator=f"L-{index}", customer_email=value)
        for index, value in email.items()
    ] + [
        ReservationDetail(locator="L-2", customer_avantio_id="77"),
        ReservationDetail(locator="L-3", customer_avantio_id="77"),
    ])
    db.commit()

    result = retention_view(db, target_year=TARGET, today=TODAY)
    assert {item["key"] for item in result["items"]} == {
        "bea uno", "carl dos", "dan tres", "hal berg", "lia mas",
    }
    assert result["summary"]["household"] == 2  # Ana and Jo

    # The next year Pedro's stay is history: Ana is back on the list.
    later = retention_view(db, target_year=TARGET + 1, today=TODAY)
    assert "ana ruiz" in {item["key"] for item in later["items"]}


def test_requests_outside_the_month_range_are_listed(asked):
    # Only May-June stays: the requests for other months of the year are listed, not hidden.
    result = retention_view(asked, target_year=TARGET, today=TODAY, month_from=5, month_to=6)
    by_name = {item["key"]: item for item in result["items"]}
    assert set(by_name) == {"hugo lago", "geirid haugli", "iris mar", "jon gil", "kai sol"}
    assert result["summary"]["open_inquiries"] == 0
    assert by_name["kai sol"]["inquiries"] == []  # a 2027 request is not for this year
    assert by_name["jon gil"]["inquiries"] == [{
        "locator": "L-9", "start_date": date(TARGET, 3, 1), "end_date": date(TARGET, 3, 5),
        "created_on": date(TARGET, 2, 1), "follow_status": "Para revisar (acción pendiente)",
        "follow_kind": "pending", "note": None,
    }]
    assert by_name["iris mar"]["inquiries"][0]["note"] == "15.11 DESESTIMADA sin respuesta"
    assert "01/03/2026 · Para revisar (acción pendiente)" in retention_csv(result["items"])


def test_garages_are_listed_but_not_counted(db):
    from app.models import PropertySnapshot

    properties = ImportBatch(dataset="properties", source="upload", filename="p.csv",
                             checksum="props", status="valid")
    db.add(properties)
    db.flush()
    for property_id, name, category in (
        ("APT", "AVDA. BLQ.A - 1ºA", "Apartamento"),
        ("G1", "Plaza 1", "Garaje"),
        ("G2", "Garaje Avda.- 18", ""),  # no category: the name tells
    ):
        db.add(PropertySnapshot(
            batch_id=properties.id, source_row=1, row_hash=property_id, property_id=property_id,
            name=name, status_original="Activado", active=True, category=category,
            capacity=4, building=None, city="Albir",
        ))
    batch = ImportBatch(dataset="reservations", source="upload", filename="r.csv",
                        checksum="res", status="valid")
    db.add(batch)
    db.flush()
    for locator, name, property_id, start, nights, total in (
        ("APT-1", "Roland Carlquist", "APT", date(2024, 12, 2), 30, 2800),
        ("G1-1", "Roland Carlquist", "G1", date(2024, 12, 2), 30, 150),
        # The garage is the latest booking: it must not become the latest stay.
        ("G2-1", "Roland Carlquist", "G2", date(2025, 12, 3), 32, 150),
        ("G1-2", "Solo Garaje", "G1", date(2025, 3, 1), 10, 100),
    ):
        db.add(ReservationSnapshot(
            batch_id=batch.id, source_row=1, row_hash=locator, locator=locator,
            property_id=property_id, status_original="paid", status="paid",
            created_on=date(start.year, 1, 10), start_date=start, end_date=start,
            nights=nights, adults=1, children=0, infants=0, display_name=name,
            portal="Albir Confort", total=total, net=total, tax=0, paid=total, pending=0,
        ))
    db.commit()

    result = retention_view(db, target_year=TARGET)
    assert [item["key"] for item in result["items"]] == ["roland carlquist"]
    roland = result["items"][0]
    assert (roland["stays"], roland["nights"], roland["total"]) == (1, 30, 2800)
    assert roland["years"] == [2024]
    assert roland["last_locator"] == "APT-1"
    assert roland["property_name"] == "AVDA. BLQ.A - 1ºA"
    assert [(stay["locator"], stay["is_garage"]) for stay in roland["history"]] == [
        ("G2-1", True), ("G1-1", True), ("APT-1", False),
    ]
    assert retention_view(db, target_year=TARGET, min_stays=2)["items"] == []


def test_month_range_over_the_new_year_is_one_season(db):
    from app.retention import season_year

    assert season_year(date(2027, 1, 5), 12, 1) == 2026
    assert season_year(date(2026, 12, 5), 12, 1) == 2026
    assert season_year(date(2027, 1, 5), 1, 3) == 2027
    assert season_year(date(2027, 1, 5), None, None) == 2027
    stays(
        db,
        # Winters 2023-24 and 2024-25, nothing since: to win back for winter 2026-27.
        ("Ana Invierno", date(2023, 12, 5), "paid", "Albir Confort"),  # L-0
        ("Ana Invierno", date(2024, 12, 5), "paid", "Albir Confort"),  # L-1
        # Already booked January 2027: back for winter 2026-27.
        ("Luis Enero", date(2025, 12, 5), "paid", "Albir Confort"),  # L-2
        ("Luis Enero", date(2027, 1, 5), "confirmed", "Albir Confort", date(2026, 11, 2)),  # L-3
        # The season reaches into 2027, so any record in 2026 or 2027 leaves the guest out:
        # a stay last January (winter 2025-26),
        ("Eva Pasada", date(2025, 1, 5), "paid", "Albir Confort"),  # L-4
        ("Eva Pasada", date(2026, 1, 3), "paid", "Albir Confort"),  # L-5
        # a cancellation next October,
        ("Olga Sanz", date(2024, 12, 5), "paid", "Albir Confort"),  # L-6
        ("Olga Sanz", date(2027, 10, 1), "cancelled", "Albir Confort"),  # L-7
        # an abandoned cart this June,
        ("Pia Mar", date(2024, 12, 5), "paid", "Albir Confort"),  # L-8
        ("Pia Mar", date(2026, 6, 1), "abandoned_cart", "Albir Confort"),  # L-9
        # or a request of the partner, with the couple's email, for August 2027.
        ("Quim Roca", date(2024, 12, 5), "paid", "Albir Confort"),  # L-10
        ("Rut Roca", date(2027, 8, 1), "inquiry", "Albir Confort", date(2026, 11, 1)),  # L-11
        # Winter 2022-23 is outside the reference seasons 2023-2025.
        ("Rosa Vieja", date(2023, 1, 5), "paid", "Albir Confort"),  # L-12
    )
    db.add_all([
        ReservationDetail(locator="L-10", customer_email="roca@example.test"),
        ReservationDetail(locator="L-11", customer_email="roca@example.test"),
    ])
    db.commit()
    result = retention_view(db, target_year=TARGET, month_from=12, month_to=1, today=TODAY)
    by_key = {item["key"]: item for item in result["items"]}
    assert sorted(by_key) == ["ana invierno"]
    assert by_key["ana invierno"]["years"] == [2023, 2024]
    assert result["summary"]["season_records"] == 4  # Eva, Olga, Pia, Quim
    assert {"year": 2026, "reservations": 1} in result["years_available"]

    # Without a season over the new year the stricter rule does not apply.
    plain = retention_view(db, target_year=TARGET, today=TODAY)
    assert {"olga sanz", "pia mar"} <= {item["key"] for item in plain["items"]}
    assert plain["summary"]["season_records"] == 0
