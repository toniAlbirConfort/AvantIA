from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.auth import hasher
from app.campaign_windows import escape_candidates, season_bounds, suggest_windows
from app.campaigns import is_ota_email, normalize_language, render, view_filters
from app.config import get_settings
from app.customers import is_do_not_use
from app.db import get_db
from app.main import app
from app.models import (
    Customer,
    ImportBatch,
    MailingCampaign,
    MailingRecipient,
    MailingSuppression,
    PropertySnapshot,
    ReservationSnapshot,
    TariffHoliday,
    User,
)
from app.retention import retention_view

FILTERS = {"target_year": 2026, "base_years": [2023, 2024, 2025]}
TODAY = date(2025, 12, 1)


def add_customer(db, avantio_id, first, last, **extra):
    db.add(Customer(
        avantio_id=avantio_id, batch_id=1, source_row=3, row_hash="h",
        display_name=f"{first} {last}", sort_name=f"{first} {last}".lower(),
        search_text="", first_name=first, last_name=last, **extra,
    ))


def add_reservation(db, batch_id, locator, name, start, end, property_id="P1"):
    db.add(ReservationSnapshot(
        batch_id=batch_id, source_row=3, row_hash="h", locator=locator,
        property_id=property_id, status_original="paid", status="paid",
        created_on=date(start.year - 1, 11, 10), start_date=start, end_date=end,
        nights=(end - start).days, adults=2, children=0, infants=0, display_name=name,
        portal="Albir Confort", total=700, net=630, tax=70, paid=700, pending=0,
    ))


@pytest.fixture
def data(db):
    db.add(ImportBatch(dataset="customers", source="upload", filename="c.csv",
                       checksum="cust", status="valid"))
    db.flush()
    add_customer(db, "1", "Ana", "García", email="Ana@Example.test", email_opt_in=True,
                 language="Español")
    add_customer(db, "2", "Jan", "de Vries", email="jan@example.test", email_opt_in=True,
                 language="Neerlandés")
    add_customer(db, "3", "Tom", "Smith", email="tom@example.test", email_opt_in=False)
    add_customer(db, "4", "Mar", "Sol", email="mar1@example.test", email_opt_in=True)
    add_customer(db, "5", "Mar", "Sol", email="mar2@example.test", email_opt_in=True)
    add_customer(db, "6", "Eva", "Ota", email="x1@guest.booking.com", email_opt_in=True)
    add_customer(db, "7", "Ola", "Nord", email="ola@example.test", email_opt_in=True,
                 language="Sueco")
    add_customer(db, "8", "Old", "Timer", email="old@example.test", email_opt_in=True)
    db.add(ImportBatch(dataset="properties", source="upload", filename="p.csv",
                       checksum="prop", status="valid"))
    db.flush()
    property_batch = db.scalar(select(ImportBatch.id).where(ImportBatch.checksum == "prop"))
    for index, (property_id, category) in enumerate(
        [("P1", "Apartamento"), ("P2", "Apartamento"), ("G1", "Garaje")]
    ):
        db.add(PropertySnapshot(
            batch_id=property_batch, source_row=index + 3, row_hash="h",
            property_id=property_id, name=f"Casa {property_id}", status_original="Activo",
            active=True, category=category, capacity=4,
        ))
    batch = ImportBatch(dataset="reservations", source="upload", filename="r.csv",
                        checksum="res", status="valid")
    db.add(batch)
    db.flush()
    # Everyone last came in 2025 except Old Timer (2023). Ana usually stays in P1 (July
    # 2023 and 2024) but last came to P2 (August 2025).
    stays = [("Ana García", 2024, 7, "P1"), ("Ana García", 2025, 8, "P2"),
             ("Ana García", 2023, 7, "P1"), ("Jan de Vries", 2025, 8),
             ("Tom Smith", 2025, 8), ("Mar Sol", 2025, 8), ("Eva Ota", 2025, 8),
             ("Ola Nord", 2025, 8), ("Nadie Conocido", 2025, 8), ("Old Timer", 2023, 8)]
    for index, (name, year, month, *rest) in enumerate(stays):
        add_reservation(db, batch.id, f"L-{index}", name, date(year, month, 1),
                        date(year, month, 8), property_id=rest[0] if rest else "P1")
    # 2026: P1 is taken the week of 4 July; P2 the week of 1 August.
    add_reservation(db, batch.id, "F-1", "Otro Cliente", date(2026, 7, 4), date(2026, 7, 11))
    add_reservation(db, batch.id, "F-2", "Otro Cliente", date(2026, 8, 1), date(2026, 8, 8),
                    property_id="P2")
    db.commit()
    return db


@pytest.fixture
def client(data, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "app_secret", "unit-test-secret-with-more-than-32-characters")
    data.add(User(username="operator", password_hash=hasher.hash("very-long-test-password"),
                  role="operator"))
    data.commit()
    app.dependency_overrides[get_db] = lambda: data
    try:
        with TestClient(app) as test_client:
            token = test_client.post("/api/login", json={
                "username": "operator", "password": "very-long-test-password",
            }).json()["token"]
            test_client.headers["Authorization"] = f"Bearer {token}"
            yield test_client
    finally:
        app.dependency_overrides.clear()


def test_language_and_ota_helpers():
    assert normalize_language("Español") == "es"
    assert normalize_language("nl-BE") == "nl"
    assert normalize_language("Noruego") == "nb"
    assert normalize_language("Sueco") is None
    assert is_ota_email("x@guest.booking.com")
    assert not is_ota_email("ana@example.test")


def test_create_campaign_freezes_audience_with_reasons(client, data):
    response = client.post("/api/campaigns", json={"filters": FILTERS})
    assert response.status_code == 200, response.text
    body = response.json()
    audience = body["audience"]
    assert audience["candidates"] == 8
    assert audience["included"] == 5  # Ana, Jan, Tom, Ola and Old Timer
    reasons = {item["reason"]: item["count"] for item in audience["reasons"]}
    assert reasons == {"no_match": 1, "ambiguous": 1, "ota_email": 1}
    rows = {
        row.display_name: row for row in data.scalars(select(MailingRecipient))
    }
    assert rows["Ana García"].email == "ana@example.test"
    assert rows["Ana García"].language == "es"
    assert rows["Ana García"].first_name == "Ana"
    assert rows["Ana García"].data["stays"] == 3
    # Without "Newsletters" in Avantio the guest is still written to; the flag is kept.
    assert rows["Tom Smith"].status == "included"
    assert rows["Tom Smith"].data["email_opt_in"] is False
    assert rows["Ana García"].data["email_opt_in"] is True
    assert rows["Ana García"].data["months"] == [7, 8]
    assert rows["Ana García"].data["property_id"] == "P1"
    # However long ago they came, the email recalls their last stay and its apartment.
    assert rows["Old Timer"].status == "included"
    assert rows["Ana García"].data["last_property_id"] == "P2"
    assert rows["Ana García"].data["last_property_name"] == "Casa P2"
    # Unknown languages get the English text.
    assert rows["Ola Nord"].language == "en"
    assert rows["Ola Nord"].language_raw == "Sueco"


def test_do_not_use_mark_is_recognised_however_written():
    for name in ("(NO USAR) Ana Gil", "( no usar) Ana", "*NO USAR Ana", "Ana (NO USAR(",
                 "Ana Gil no usar)", "(Nó Usar) Ana"):
        assert is_do_not_use(name), name
    assert not is_do_not_use("Ana Gil")
    assert not is_do_not_use("Nousar Gil")
    assert not is_do_not_use(None)


def test_guests_marked_do_not_use_never_get_the_campaign(client, data):
    batch = data.scalar(select(ImportBatch.id).where(ImportBatch.checksum == "res"))
    # The guest's own name carries the mark.
    add_customer(data, "20", "(NO USAR) Pia", "Gil", email="pia@example.test")
    add_reservation(data, batch, "N-1", "(NO USAR) Pia Gil", date(2025, 8, 1), date(2025, 8, 8))
    # A clean name, but another card of the same person (same document) is marked.
    add_customer(data, "21", "Iva", "Lis", email="iva@example.test", document_number="X1234567")
    add_customer(data, "22", "(no usar) Iva", "Lis", email="iva@example.test",
                 document_number="X1234567")
    add_reservation(data, batch, "N-2", "Iva Lis", date(2025, 8, 1), date(2025, 8, 8))
    data.commit()

    body = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    reasons = {item["reason"]: item["count"] for item in body["audience"]["reasons"]}
    assert reasons["do_not_use"] == 2
    assert body["audience"]["included"] == 5  # the same guests as without them
    rows = {row.display_name: row for row in data.scalars(select(MailingRecipient))}
    for name in ("(NO USAR) Pia Gil", "Iva Lis"):
        assert rows[name].status == "excluded"
        assert rows[name].exclusion_reason == "do_not_use"
    # It is not a manual exclusion: the operator cannot include them again.
    assert client.patch(
        f"/api/campaigns/{body['id']}/recipients/{rows['Iva Lis'].id}", json={"excluded": False}
    ).status_code == 400
    # The retention list still shows them, flagged.
    flags = {
        item["display_name"]: item["do_not_use"]
        for item in retention_view(data, **view_filters(FILTERS), limit=100, today=TODAY)["items"]
    }
    assert flags["(NO USAR) Pia Gil"] and flags["Iva Lis"]
    assert not flags["Ana García"]


def test_min_stays_is_the_operators_choice(client):
    body = client.post(
        "/api/campaigns", json={"filters": {**FILTERS, "min_stays": 2}}
    ).json()
    assert body["audience"]["candidates"] == 1
    assert body["audience"]["included"] == 1


def test_manual_exclusion_survives_rebuild_and_suppression_applies(client, data):
    campaign = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    jan = data.scalar(select(MailingRecipient).where(
        MailingRecipient.display_name == "Jan de Vries"
    ))
    response = client.patch(
        f"/api/campaigns/{campaign['id']}/recipients/{jan.id}", json={"excluded": True}
    )
    assert response.json()["audience"]["included"] == 4
    # The send counter follows the exclusion, so the button never shows a stale number.
    assert response.json()["send"]["pending"] == 4
    data.add(MailingSuppression(email="ana@example.test", reason="unsubscribe"))
    data.commit()
    rebuilt = client.post(f"/api/campaigns/{campaign['id']}/audience").json()["audience"]
    reasons = {item["reason"]: item["count"] for item in rebuilt["reasons"]}
    assert reasons["manual"] == 1 and reasons["suppressed"] == 1
    assert rebuilt["included"] == 3
    # A legal exclusion cannot be undone from the screen.
    ana = data.scalar(select(MailingRecipient).where(
        MailingRecipient.display_name == "Ana García"
    ))
    assert client.patch(
        f"/api/campaigns/{campaign['id']}/recipients/{ana.id}", json={"excluded": False}
    ).status_code == 400


def test_preview_is_personalised_and_escaped(client, data):
    campaign = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    ana = data.scalar(select(MailingRecipient).where(
        MailingRecipient.display_name == "Ana García"
    ))
    preview = client.get(
        f"/api/campaigns/{campaign['id']}/preview", params={"recipient_id": ana.id}
    ).json()
    assert preview["language"] == "es"
    assert preview["to"] == "ana@example.test"
    assert "Hola, Ana:" in preview["html"]
    assert "recibirte en nuestros apartamentos en agosto de 2025" in preview["text"]
    # Availability campaigns carry no discount unless the operator adds one.
    assert campaign["offer"]["code"] == ""
    assert "Tu ventaja exclusiva" not in preview["html"]
    assert f"/api/public/campaigns/unsubscribe/{ana.token}" in preview["html"]
    assert preview["warnings"] == []  # No dates is allowed: the email has no table.

    content = campaign["content"]
    content["es"]["body"] = "<script>alert(1)</script> {desconocida}"
    draft = client.post(
        f"/api/campaigns/{campaign['id']}/preview",
        json={"content": content, "offer": campaign["offer"], "recipient_id": ana.id},
    ).json()
    assert "<script>" not in draft["html"]
    assert any("{desconocida}" in item for item in draft["warnings"])


def test_language_without_text_falls_back_to_english(data):
    campaign = MailingCampaign(
        name="x", filters=FILTERS, offer={"code": "", "valid_until": "", "cta_url": ""},
        content={"en": {"subject": "Hi", "preheader": "", "headline": "Back",
                        "body": "Text", "offer": "", "cta_label": ""}},
    )
    recipient = MailingRecipient(
        campaign_id=1, guest_key="k", display_name="Jan", first_name="Jan",
        email="jan@example.test", language="nl", data={}, token="t",
    )
    preview = render(campaign, language="nl", recipient=recipient)
    assert preview["language"] == "en"
    assert any("inglés" in item for item in preview["warnings"])


def test_update_validates_content_and_offer(client):
    campaign = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    url = f"/api/campaigns/{campaign['id']}"
    assert client.patch(url, json={"offer": {"cta_url": "http://insecure"}}).status_code == 400
    assert client.patch(url, json={"content": {"es": campaign["content"]["es"]}}).status_code == 400
    ok = client.patch(url, json={"name": "Verano", "offer": {
        "code": "verano26", "valid_until": "2026-03-31", "cta_url": "https://example.test/",
    }}).json()
    assert ok["name"] == "Verano" and ok["offer"]["code"] == "VERANO26"


def test_unsubscribe_link_suppresses_the_address(client, data):
    campaign = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    ana = data.scalar(select(MailingRecipient).where(
        MailingRecipient.display_name == "Ana García"
    ))
    ana.send_status = "sent"
    data.commit()
    operator = client.headers.pop("Authorization")
    page = client.get(f"/api/public/campaigns/unsubscribe/{ana.token}")
    assert page.status_code == 200 and "Confirmar la baja" in page.text
    done = client.post(f"/api/public/campaigns/unsubscribe/{ana.token}")
    assert done.status_code == 200
    assert data.scalar(select(MailingSuppression.email)) == "ana@example.test"
    assert client.get("/api/public/campaigns/unsubscribe/nope").status_code == 404
    # Brevo never hears of it, but the campaign's results count it.
    client.headers["Authorization"] = operator
    stats = client.get(f"/api/campaigns/{campaign['id']}").json()["brevo"]
    assert stats["counts"]["unsubscribed"] == 1 and stats["last_event_at"]
    assert [(item["email"], item["outcome"]) for item in stats["people"]] == [
        ("ana@example.test", "unsubscribed")
    ]
    # No click on the link in the email: the mail program's own unsubscribe button.
    assert stats["people"][0]["unsubscribe_source"] == "mail_button"
    assert stats["people"][0]["unsubscribed_at"]
    listed = client.get(f"/api/campaigns/{campaign['id']}/recipients").json()["items"]
    assert {item["outcome"] for item in listed if item["id"] == ana.id} == {"unsubscribed"}


def test_windows_are_validated_and_matched_to_each_guest(client, data):
    campaign = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    url = f"/api/campaigns/{campaign['id']}"
    assert client.patch(url, json={"windows": [
        {"start": "2026-07-11", "end": "2026-07-04"},
    ]}).status_code == 400
    windows = [
        {"start": "2026-08-01", "end": "2026-08-08", "source": "suggested"},
        {"start": "2026-07-04", "end": "2026-07-11"},
        {"start": "2026-07-04", "end": "2026-07-11"},  # Repeated: kept once.
        {"start": "2026-05-02", "end": "2026-05-09"},
        {"start": "2026-10-03", "end": "2026-10-10"},
    ]
    body = client.patch(url, json={"windows": windows}).json()
    assert [item["start"] for item in body["windows"]] == [
        "2026-05-02", "2026-07-04", "2026-08-01", "2026-10-03",
    ]
    # Garages never count: two apartments, one taken in early July and one in August.
    status = {item["start"]: item["free_units"] for item in body["windows"]}
    assert status == {"2026-05-02": 2, "2026-07-04": 1, "2026-08-01": 1, "2026-10-03": 2}
    assert all(item["units"] == 2 for item in body["windows"])

    ana = data.scalar(select(MailingRecipient).where(
        MailingRecipient.display_name == "Ana García"
    ))
    preview = client.get(f"{url}/preview", params={"recipient_id": ana.id}).json()
    # Ana usually comes in July and August: those come first, in date order.
    chosen = {item["start"]: item for item in preview["windows"]}
    assert list(chosen) == ["2026-05-02", "2026-07-04", "2026-08-01"]
    assert chosen["2026-07-04"]["own_free"] is True  # P2, her last apartment, is free.
    assert chosen["2026-08-01"]["own_free"] is False  # P2 is taken that week.
    assert "Fechas libres para ti" in preview["html"]
    assert "Del 1 al 8 de agosto de 2026" in preview["html"]
    assert "Casa P2 está libre" in preview["html"]
    assert "Apartamentos disponibles en Albir" in preview["html"]
    assert "FECHAS LIBRES PARA TI" in preview["text"]
    assert not preview["warnings"]


def test_full_windows_are_never_offered(data):
    campaign = MailingCampaign(
        name="x", filters=FILTERS, offer={"code": "", "valid_until": "", "cta_url": ""},
        content={"en": {"subject": "Hi", "preheader": "", "headline": "Back",
                        "body": "Text", "offer": "", "cta_label": ""}},
        windows=[{"id": "w", "start": "2026-07-04", "end": "2026-07-11", "source": "manual"}],
    )
    recipient = MailingRecipient(
        campaign_id=1, guest_key="k", display_name="Jan", first_name="Jan",
        email="jan@example.test", language="en", data={"months": [7]}, token="t",
    )
    full = {"w": {"free": set(), "units": 2}}
    preview = render(campaign, language="en", recipient=recipient, availability=full)
    assert preview["windows"] == []
    assert "Ninguna de las fechas ofrecidas tiene apartamentos libres" in preview["warnings"]


def test_suggestions_list_weeks_with_free_apartments(client, data):
    campaign = client.post(
        "/api/campaigns", json={"filters": {**FILTERS, "month_from": 7, "month_to": 8}}
    ).json()
    response = client.get(f"/api/campaigns/{campaign['id']}/windows/suggestions")
    assert response.status_code == 200 and response.json()["target_year"] == 2026

    result = suggest_windows(data, 2026, month_from=7, month_to=8, today=TODAY)
    assert result["units"] == 2
    assert result["arrival_weekday"] == 4  # Most stays in the data arrive on a Friday.
    weeks = {item["start"]: item for item in result["weeks"]}
    assert all(item["start"][5:7] in ("07", "08") for item in result["weeks"])
    assert all(date.fromisoformat(item["start"]).weekday() == 4 for item in result["weeks"])
    assert weeks["2026-07-03"]["free_units"] == 1  # P1 is taken from 4 July.
    assert weeks["2026-07-17"]["free_units"] == 2
    # Behind last year on the same date: nothing booked yet for the weeks guests filled.
    assert weeks["2026-07-31"]["suggested"]
    assert suggest_windows(data, 2026, today=date(2026, 12, 28))["weeks"] == []


def test_test_send_goes_only_to_internal_addresses(client, data, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.test")
    monkeypatch.setattr(settings, "smtp_from", "reservas@albirconfort.es")
    sent = []
    monkeypatch.setattr("app.integrations._deliver", sent.append)
    campaign = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    ana = data.scalar(select(MailingRecipient).where(
        MailingRecipient.display_name == "Ana García"
    ))
    payload = {"content": campaign["content"], "offer": campaign["offer"],
               "windows": [{"start": "2026-08-01", "end": "2026-08-08"}],
               "recipient_id": ana.id}
    url = f"/api/campaigns/{campaign['id']}/test-send"
    refused = client.post(url, json={**payload, "to": "ana@example.test"})
    assert refused.status_code == 400 and "internas" in refused.json()["detail"]
    assert not sent

    response = client.post(url, json={**payload, "to": "toni@albirconfort.es"})
    assert response.status_code == 200, response.text
    message = sent[0]
    assert message["To"] == "toni@albirconfort.es"
    assert message["Subject"].startswith("[PRUEBA] ")
    html_part = message.get_body(("html",)).get_content()
    assert html_part.startswith("<!doctype html>")
    assert "Hola, Ana:" in html_part and "Fechas libres para ti" in html_part
    # The test's unsubscribe link must not unsubscribe Ana.
    assert ana.token not in html_part and "/unsubscribe/prueba" in html_part
    assert "cid:" in html_part  # Letterhead and signature travel as inline images.
    assert campaign["test_to"] == "toni@albirconfort.es"


WINTER_HOLIDAYS = {
    date(2026, 12, 6): ["Día de la Constitución Española"],
    date(2026, 12, 8): ["Inmaculada Concepción"],
    date(2026, 12, 25): ["Natividad del Señor"],
    date(2027, 1, 1): ["Año Nuevo"],
    date(2027, 1, 6): ["Epifanía del Señor"],
}


def test_escapes_join_holidays_to_the_weekend():
    first, end = season_bounds(2026, 12, 1)
    assert (first, end) == (date(2026, 12, 1), date(2027, 2, 1))
    assert season_bounds(2026, 7, 8) == (date(2026, 7, 1), date(2026, 9, 1))
    assert season_bounds(2026, 11, 12) == (date(2026, 11, 1), date(2027, 1, 1))
    items = escape_candidates(WINTER_HOLIDAYS, first, end)
    holidays = [(item["start"], item["end"], item["label"]) for item in items
                if item["kind"] == "holiday"]
    assert holidays == [
        # Sunday 6 and Tuesday 8: Monday 7 bridges them into one break.
        (date(2026, 12, 4), date(2026, 12, 8),
         "Día de la Constitución Española · Inmaculada Concepción"),
        (date(2026, 12, 24), date(2026, 12, 27), "Natividad del Señor"),
        (date(2026, 12, 31), date(2027, 1, 3), "Año Nuevo"),
        # A lone Wednesday: three nights ending on the holiday, its eve included.
        (date(2027, 1, 3), date(2027, 1, 6), "Epifanía del Señor"),
    ]
    weekends = [item for item in items if item["kind"] == "long_weekend"]
    assert all(item["start"].weekday() == 3 and (item["end"] - item["start"]).days == 3
               for item in weekends)
    # No long weekend overlaps a holiday break (3 December runs into the Constitución).
    assert date(2026, 12, 3) not in {item["start"] for item in weekends}
    assert date(2026, 12, 10) in {item["start"] for item in weekends}
    assert all(first <= item["start"] < end for item in items)


def test_escape_suggestions_over_the_new_year(client, data):
    for day, names in WINTER_HOLIDAYS.items():
        data.add(TariffHoliday(holiday_date=day, name=names[0], scope="national"))
    data.add(TariffHoliday(holiday_date=date(2027, 1, 22), name="Fiesta local",
                           scope="municipal"))
    data.commit()
    result = suggest_windows(data, 2026, month_from=12, month_to=1, kind="escapes",
                             today=date(2026, 12, 2))
    starts = {item["start"]: item for item in result["weeks"]}
    assert result["period"] == {"start": "2026-12-01", "end": "2027-02-01"}
    # The Constitución break starts in two days: too late to offer.
    assert "2026-12-04" not in starts
    assert starts["2026-12-24"]["label"] == "Natividad del Señor"
    assert starts["2026-12-24"]["nights"] == 3 and starts["2026-12-24"]["free_units"] == 2
    assert starts["2027-01-03"]["end"] == "2027-01-06"
    # Local holidays do not make breaks: travellers plan around their own.
    assert starts["2027-01-21"]["kind"] == "long_weekend"
    campaign = client.post("/api/campaigns", json={
        "template": "escape", "filters": {**FILTERS, "month_from": 12, "month_to": 1},
    }).json()
    response = client.get(
        f"/api/campaigns/{campaign['id']}/windows/suggestions", params={"kind": "escapes"}
    )
    assert response.status_code == 200 and response.json()["kind"] == "escapes"
    assert client.get(
        f"/api/campaigns/{campaign['id']}/windows/suggestions", params={"kind": "meses"}
    ).status_code == 422


def test_escape_template_and_window_labels(client):
    campaign = client.post("/api/campaigns", json={
        "template": "escape", "filters": {**FILTERS, "month_from": 12, "month_to": 1},
    }).json()
    assert campaign["template"] == "escape" and campaign["name"] == "Escapadas 2026-27"
    assert campaign["content"]["es"]["offer"] == (
        "Escapadas desde 3 noches, para estancias hasta el 31 de enero"
    )
    assert campaign["defaults"]["en"] == campaign["content"]["en"]
    assert {item["code"] for item in campaign["templates"]} == {
        "recovery", "escape", "escape_postcard",
    }
    for fields in campaign["content"].values():
        assert "3" in fields["offer"]
    updated = client.patch(f"/api/campaigns/{campaign['id']}", json={
        "template": "recovery",
        "windows": [{"start": "2026-12-24", "end": "2026-12-27", "source": "suggested",
                     "label": "Natividad del Señor"}],
    }).json()
    assert updated["template"] == "recovery"
    assert updated["defaults"]["es"]["subject"].startswith("Albir te espera")
    assert updated["windows"][0]["label"] == "Natividad del Señor"
    assert client.post("/api/campaigns", json={
        "template": "otra", "filters": FILTERS,
    }).status_code == 422


def test_public_campaign_assets(client):
    client.headers.pop("Authorization")
    assert client.get("/api/public/campaigns/assets/header.jpg").status_code == 200
    assert client.get("/api/public/campaigns/assets/otra.png").status_code == 404


def test_escape_badge_and_family_line(client):
    campaign = client.post("/api/campaigns", json={
        "template": "escape", "filters": {**FILTERS, "month_from": 12, "month_to": 1},
    }).json()
    for fields in campaign["content"].values():
        assert fields["badge"].startswith("☀️") and "100" in fields["badge"]
        assert "🏡" not in fields["body"] and "3" in fields["line_3"]
    url = f"/api/campaigns/{campaign['id']}/preview"
    page = client.get(url, params={"language": "es"}).json()
    assert "Albir se disfruta al 100 %" in page["html"] and "#FFD23F" in page["html"]
    assert "apartamentos de 3 dormitorios" in page["html"]
    assert page["text"].startswith("☀️ Albir se disfruta al 100 %")
    plain = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    assert all(fields["badge"] == "" for fields in plain["content"].values())
    assert "#FFD23F" not in client.get(
        f"/api/campaigns/{plain['id']}/preview", params={"language": "es"}
    ).json()["html"]


def test_escape_postcard_style(client):
    campaign = client.post("/api/campaigns", json={
        "template": "escape_postcard", "filters": FILTERS,
    }).json()
    assert campaign["name"].startswith("Escapadas")
    assert {item["code"] for item in campaign["templates"]} >= {"escape", "escape_postcard"}
    for fields in campaign["content"].values():
        assert "3" in fields["badge"] and "3" in fields["line_3"] and fields["line_1"]
    url = f"/api/campaigns/{campaign['id']}/preview"
    page = client.get(url, params={"language": "es"}).json()["html"]
    assert "El invierno se lleva mejor con sol" in page
    assert "#B4472F" in page and "#F2B84B" in page and "Georgia" in page
    assert "#275A84" not in page and "#FFD23F" not in page
    # The draft preview follows the template chosen in the editor, saved or not.
    plain = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    body = {"content": plain["content"], "offer": plain["offer"], "language": "es"}
    preview = f"/api/campaigns/{plain['id']}/preview"
    assert "#275A84" in client.post(preview, json=body).json()["html"]
    assert "#B4472F" in client.post(
        preview, json={**body, "template": "escape_postcard"}
    ).json()["html"]


def test_line_and_dates_follow_the_apartment_size(client, data, monkeypatch):
    from app import campaign_windows
    from app.models import MailingRecipient

    # Ana last stayed in P2, a 3-bedroom apartment; P1 has 1 bedroom.
    monkeypatch.setattr(campaign_windows, "property_bedrooms", lambda db: {"P1": 1, "P2": 3})
    campaign = client.post("/api/campaigns", json={
        "template": "escape", "filters": FILTERS,
    }).json()
    ana = data.scalar(select(MailingRecipient).where(
        MailingRecipient.campaign_id == campaign["id"],
        MailingRecipient.email == "ana@example.test",
    ))
    assert ana.data["bedrooms"] == 3
    # 4-7 July: only P2 is free. 1-8 August: only P1 is free, too small for her.
    client.patch(f"/api/campaigns/{campaign['id']}", json={
        "windows": [{"start": "2026-07-04", "end": "2026-07-07"},
                    {"start": "2026-08-01", "end": "2026-08-08"}],
    })
    url = f"/api/campaigns/{campaign['id']}/preview"
    page = client.get(url, params={"recipient_id": ana.id}).json()
    assert "apartamentos de 3 dormitorios te esperan" in page["html"]
    assert "Tu rincón en Albir" not in page["html"]
    assert [item["start"] for item in page["windows"]] == ["2026-07-04"]
    # The sample guest shows the line of the size chosen in the editor.
    body = {"content": campaign["content"], "offer": campaign["offer"], "language": "es"}
    sample = client.post(url, json={**body, "sample_bedrooms": 1}).json()
    assert "Tu rincón en Albir te espera" in sample["html"]
    assert "3 dormitorios te esperan" not in sample["html"]
    # A guest of an apartment without a known size gets no line and every open date.
    monkeypatch.setattr(campaign_windows, "property_bedrooms", lambda db: {})
    data.expire_all()
    ana.data = {**ana.data, "bedrooms": None}
    data.commit()
    page = client.get(url, params={"recipient_id": ana.id}).json()
    assert "te esperan" not in page["html"] and len(page["windows"]) == 2


def test_group_bedrooms_reads_the_tariff_group_names():
    from app.campaign_windows import group_bedrooms

    assert group_bedrooms("Albir Confort 1 dormitorio") == 1
    assert group_bedrooms("AVENIDA 2 dorm / Golf II -2112-") == 2
    assert group_bedrooms("ESTRELLA 2 dormitorios") == 2
    assert group_bedrooms("AVENIDA 3 dormitorios") == 3
    assert group_bedrooms("Grupo SA") is None and group_bedrooms(None) is None


def test_brevo_webhook(client, data, monkeypatch):
    from app.models import MailingEvent, MailingSuppression, Notification

    campaign = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    assert campaign["brevo"]["tag"] == f"avantia-{campaign['id']}"
    assert campaign["brevo"]["last_event_at"] is None
    url = "/webhooks/brevo"
    event = {
        "id": 1, "camp_id": 77, "email": "Ana@Example.test", "event": "delivered",
        "tag": f"avantia-{campaign['id']}", "ts_event": 1796650000,
    }
    operator = client.headers.pop("Authorization")
    assert client.post(url, json=event).status_code == 503  # No token configured.
    monkeypatch.setattr(get_settings(), "brevo_webhook_token", "brevo-test-token")
    assert client.post(url, json=event).status_code == 401
    assert client.post(url, json=event, headers={"Authorization": "Bearer otro"}).status_code == 401
    auth = {"Authorization": "Bearer brevo-test-token"}
    response = client.post(url, json=event, headers=auth)
    assert response.status_code == 200 and response.json()["stored"] == 1
    # The same event again, an event of another campaign (Dania's) and an unknown one.
    batch = [
        event,
        {**event, "tag": "recovery-12", "event": "click"},
        {**event, "event": "sent"},
        {**event, "event": "click", "URL": "https://example.test", "ts_event": 1796650100},
        {**event, "event": "spam", "email": "jan@example.test", "ts_event": 1796650200},
        {**event, "event": "hard_bounce", "email": "ola@example.test", "reason": "unknown"},
    ]
    result = client.post(url, json=batch, headers={"X-Webhook-Token": "brevo-test-token"})
    assert result.json() == {"status": "ok", "stored": 3, "ignored": 3}
    assert data.scalar(select(func.count()).select_from(MailingEvent)) == 4
    suppressed = dict(
        data.execute(select(MailingSuppression.email, MailingSuppression.reason)).all()
    )
    assert suppressed == {"jan@example.test": "spam", "ola@example.test": "hard_bounce"}
    alert = data.scalar(select(Notification).where(Notification.kind == "campaign.spam_complaint"))
    assert alert.link == f"/campaigns/{campaign['id']}" and alert.occurrences == 1
    client.post(url, json={**event, "event": "spam", "email": "mar1@example.test"}, headers=auth)
    data.refresh(alert)
    assert alert.occurrences == 2  # One open notification per campaign.
    assert data.scalar(select(func.count()).select_from(Notification).where(
        Notification.kind == "campaign.spam_complaint")) == 1
    # The campaign shows the results and each recipient's strongest outcome.
    client.headers["Authorization"] = operator
    detail = client.get(f"/api/campaigns/{campaign['id']}").json()["brevo"]
    assert detail["counts"]["delivered"] == 1 and detail["counts"]["click"] == 1
    assert detail["counts"]["spam"] == 2 and detail["counts"]["hard_bounce"] == 1
    assert detail["last_event_at"]
    items = client.get(
        f"/api/campaigns/{campaign['id']}/recipients", params={"status": "all"}
    ).json()["items"]
    outcomes = {item["email"]: item["outcome"] for item in items}
    assert outcomes["ana@example.test"] == "click" and outcomes["jan@example.test"] == "spam"
    # The suppressed addresses leave the audience when it is recalculated.
    client.post(f"/api/campaigns/{campaign['id']}/audience")
    items = client.get(
        f"/api/campaigns/{campaign['id']}/recipients", params={"status": "excluded"}
    ).json()["items"]
    assert {item["email"] for item in items if item["exclusion_reason"] == "suppressed"} >= {
        "jan@example.test", "ola@example.test",
    }


def test_campaign_public_url_wins_over_the_office_address(monkeypatch):
    from app.campaigns import public_asset_url, unsubscribe_url

    settings = get_settings()
    monkeypatch.setattr(settings, "public_base_url", "http://192.168.0.158")
    monkeypatch.setattr(settings, "campaign_public_url", "")
    assert unsubscribe_url("t").startswith("http://192.168.0.158/")
    monkeypatch.setattr(settings, "campaign_public_url", "https://holidays.example.test/")
    assert unsubscribe_url("t") == "https://holidays.example.test/api/public/campaigns/unsubscribe/t"
    assert public_asset_url("header.jpg").startswith("https://holidays.example.test/api/public/")


def _ready_to_send(client, data, monkeypatch):
    """A campaign with dates, sending switched on and Brevo replaced by a recorder."""
    from app import campaign_send

    settings = get_settings()
    monkeypatch.setattr(settings, "campaign_sending_enabled", True)
    monkeypatch.setattr(settings, "brevo_api_key", "brevo-key")
    monkeypatch.setattr(settings, "smtp_from", "reservas@albirconfort.es")
    monkeypatch.setattr(settings, "campaign_public_url", "https://holidays.example.test")
    sent = []

    def fake_send(**kwargs):
        sent.append(kwargs)
        return f"<msg-{len(sent)}@brevo>"

    monkeypatch.setattr(campaign_send, "send_email", fake_send)
    data.scalar(select(User).where(User.username == "operator")).role = "admin"
    data.commit()
    campaign = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    client.patch(f"/api/campaigns/{campaign['id']}", json={
        "windows": [{"start": "2026-07-04", "end": "2026-07-07"}],
    })
    return campaign, sent


def test_campaign_is_sent_from_avantia_through_brevo(client, data, monkeypatch):
    from app import campaign_send
    from app.models import AuditEvent, Job

    campaign, sent = _ready_to_send(client, data, monkeypatch)
    url = f"/api/campaigns/{campaign['id']}"
    detail = client.get(url).json()["send"]
    assert detail["enabled"] and detail["sent"] == 0
    included = detail["pending"]
    assert included == client.get(url).json()["audience"]["included"]
    # The count the operator confirmed must match.
    wrong = client.post(f"{url}/send", json={"expected": included + 1})
    assert wrong.status_code == 400 and "ha cambiado" in wrong.json()["detail"]
    assert not sent
    # Jan unsubscribes before his email goes: he is skipped.
    jan = data.scalar(select(MailingRecipient).where(
        MailingRecipient.campaign_id == campaign["id"],
        MailingRecipient.email == "jan@example.test",
    ))
    started = client.post(f"{url}/send", json={"expected": included})
    assert started.status_code == 200, started.text
    assert started.json()["status"] == "sending"
    data.add(MailingSuppression(email="jan@example.test", reason="unsubscribe"))
    data.commit()
    # Nothing can change once sending started.
    assert client.patch(url, json={"name": "Otra"}).status_code == 409
    assert client.post(f"{url}/audience").status_code == 409
    assert client.delete(url).status_code == 409
    assert data.scalar(select(func.count()).select_from(Job).where(
        Job.kind == "campaign_send")) == 1

    campaign_send.run_batch(data, campaign["id"])
    data.expire_all()
    assert len(sent) == included - 1
    ana = next(item for item in sent if item["to"] == "ana@example.test")
    assert ana["tags"] == ["avantia", f"avantia-{campaign['id']}"]
    assert "Hola, Ana:" in ana["html"] and "data:image" not in ana["html"]
    assert "https://holidays.example.test/api/public/campaigns/assets/header.jpg" in ana["html"]
    assert ana["unsubscribe_url"].startswith("https://holidays.example.test/api/public/")
    assert ana["sender_email"] == "reservas@albirconfort.es"
    assert data.get(MailingRecipient, jan.id).send_status == "skipped"
    row = data.scalar(select(MailingRecipient).where(
        MailingRecipient.campaign_id == campaign["id"],
        MailingRecipient.email == "ana@example.test",
    ))
    assert row.send_status == "sent" and row.message_id.startswith("<msg-") and row.sent_at
    detail = client.get(url).json()
    assert detail["status"] == "sent" and detail["send"]["sent"] == included - 1
    assert detail["send"]["skipped"] == 1 and detail["send"]["pending"] == 0
    # Running the batch again sends nobody twice.
    campaign_send.run_batch(data, campaign["id"])
    assert len(sent) == included - 1
    assert data.scalar(select(AuditEvent).where(AuditEvent.action == "campaign.send_started"))


def test_sending_is_off_until_enabled_and_needs_an_admin(client, data, monkeypatch):
    campaign, sent = _ready_to_send(client, data, monkeypatch)
    url = f"/api/campaigns/{campaign['id']}/send"
    included = client.get(f"/api/campaigns/{campaign['id']}").json()["send"]["pending"]
    monkeypatch.setattr(get_settings(), "campaign_sending_enabled", False)
    refused = client.post(url, json={"expected": included})
    assert refused.status_code == 400 and "desactivado" in refused.json()["detail"]
    monkeypatch.setattr(get_settings(), "campaign_sending_enabled", True)
    data.scalar(select(User).where(User.username == "operator")).role = "operator"
    data.commit()
    assert client.post(url, json={"expected": included}).status_code == 403
    assert not sent


def test_brevo_failure_pauses_the_send_and_resume_continues(client, data, monkeypatch):
    from app import campaign_send
    from app.brevo_mail import BrevoMailError
    from app.models import Notification

    campaign, sent = _ready_to_send(client, data, monkeypatch)
    url = f"/api/campaigns/{campaign['id']}"
    included = client.get(url).json()["send"]["pending"]
    calls = []

    def flaky(**kwargs):
        calls.append(kwargs["to"])
        if kwargs["to"] == "jan@example.test":
            raise BrevoMailError("Dirección rechazada", permanent=True)
        if len(calls) == 3:
            raise BrevoMailError("Brevo rechazó el envío (401)")
        return f"<m{len(calls)}>"

    monkeypatch.setattr(campaign_send, "send_email", flaky)
    client.post(f"{url}/send", json={"expected": included})
    campaign_send.run_batch(data, campaign["id"])
    data.expire_all()
    detail = client.get(url).json()
    assert detail["status"] == "paused" and "401" in detail["send"]["error"]
    notice = data.scalar(select(Notification).where(Notification.kind == "campaign.send_paused"))
    assert notice is not None and notice.link == f"/campaigns/{campaign['id']}"
    # The email Brevo refused for everybody goes again; the bad address does not.
    assert detail["send"]["sent"] == 1 and detail["send"]["failed"] == 1
    monkeypatch.setattr(campaign_send, "send_email", lambda **kwargs: "<ok>")
    pending = detail["send"]["pending"]
    resumed = client.post(f"{url}/send", json={"expected": pending})
    assert resumed.status_code == 200, resumed.text
    data.refresh(notice)
    assert notice.resolved_at is not None
    campaign_send.run_batch(data, campaign["id"])
    detail = client.get(url).json()
    assert detail["status"] == "sent" and detail["send"]["sent"] == 1 + pending


def test_pause_stops_the_send(client, data, monkeypatch):
    from app import campaign_send

    campaign, sent = _ready_to_send(client, data, monkeypatch)
    url = f"/api/campaigns/{campaign['id']}"
    included = client.get(url).json()["send"]["pending"]
    client.post(f"{url}/send", json={"expected": included})
    assert client.post(f"{url}/pause").json()["status"] == "paused"
    campaign_send.run_batch(data, campaign["id"])
    assert not sent
    assert client.post(f"{url}/pause").status_code == 400


def test_test_send_goes_through_brevo_when_configured(client, data, monkeypatch):
    from app import campaigns_api

    settings = get_settings()
    monkeypatch.setattr(settings, "brevo_api_key", "brevo-key")
    monkeypatch.setattr(settings, "smtp_from", "reservas@albirconfort.es")
    sent = []
    monkeypatch.setattr(campaigns_api, "send_email", lambda **kw: sent.append(kw) or "<t>")
    campaign = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    payload = {"content": campaign["content"], "offer": campaign["offer"],
               "windows": [{"start": "2026-08-01", "end": "2026-08-08"}], "language": "es"}
    url = f"/api/campaigns/{campaign['id']}/test-send"
    assert client.post(url, json={**payload, "to": "ana@example.test"}).status_code == 400
    response = client.post(url, json={**payload, "to": "toni@albirconfort.es"})
    assert response.status_code == 200 and response.json()["via"] == "brevo"
    assert sent[0]["to"] == "toni@albirconfort.es"
    assert sent[0]["subject"].startswith("[PRUEBA] ")
    assert sent[0]["tags"] == ["avantia", f"avantia-{campaign['id']}", "avantia-test"]
    assert "data:image" not in sent[0]["html"]
    assert sent[0]["unsubscribe_url"].endswith("/unsubscribe/ejemplo")  # Nobody's link.


def test_transactional_webhook_matches_by_message_id(client, data, monkeypatch):
    from app.models import MailingEvent

    campaign = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    jan = data.scalar(select(MailingRecipient).where(
        MailingRecipient.campaign_id == campaign["id"],
        MailingRecipient.email == "jan@example.test",
    ))
    jan.message_id = "<abc@smtp-relay.mailin.fr>"
    jan.send_status = "sent"
    data.commit()
    monkeypatch.setattr(get_settings(), "brevo_webhook_token", "tok")
    operator = client.headers["Authorization"]
    client.headers["Authorization"] = "Bearer tok"
    tags = ["avantia", f"avantia-{campaign['id']}"]
    base = {"email": "jan@example.test", "message-id": "<abc@smtp-relay.mailin.fr>",
            "tags": tags, "ts_epoch": 1796650000123}
    batch = [
        {**base, "event": "delivered"},
        {**base, "event": "unique_opened"},
        {**base, "event": "request"},  # Sent: AvantIA already knows.
        {**base, "event": "blocked", "email": "ola@example.test", "message-id": "<x>"},
        # A test email to the team: stored apart, suppresses nobody.
        {**base, "event": "spam", "email": "toni@albirconfort.es", "message-id": "<t>",
         "tags": [*tags, "avantia-test"]},
        # Dania's email.
        {**base, "event": "delivered", "tags": ["dania", "recovery-mailing"]},
    ]
    result = client.post("/webhooks/brevo", json=batch).json()
    client.headers["Authorization"] = operator
    assert result == {"status": "ok", "stored": 4, "ignored": 2}
    events = data.scalars(select(MailingEvent).order_by(MailingEvent.id)).all()
    assert events[0].recipient_id == jan.id and events[0].message_id == jan.message_id
    assert events[1].event == "opened"
    assert events[3].test and events[3].recipient_id is None
    suppressed = set(data.scalars(select(MailingSuppression.email)))
    assert suppressed == {"ola@example.test"}
    stats = client.get(f"/api/campaigns/{campaign['id']}").json()["brevo"]
    assert stats["counts"]["delivered"] == 1 and stats["counts"]["blocked"] == 1
    assert stats["counts"]["spam"] == 0 and stats["test_events"] == {"spam": 1}
    # Each test email is listed apart, with its own events.
    assert len(stats["tests"]) == 1
    assert stats["tests"][0]["email"] == "toni@albirconfort.es"
    assert stats["tests"][0]["events"] == ["spam"] and stats["tests"][0]["outcome"] == "spam"
    # Who did what, per guest who was sent the email (the test email is not among them).
    people = {item["email"]: item for item in stats["people"]}
    assert set(people) == {"jan@example.test"}
    assert people["jan@example.test"]["outcome"] == "opened"
    assert people["jan@example.test"]["events"] == ["delivered", "opened"]
    assert people["jan@example.test"]["opened_at"] is not None


def test_brevo_mail_payload_and_errors(monkeypatch):
    import httpx

    from app import brevo_mail

    settings = get_settings()
    monkeypatch.setattr(settings, "brevo_api_key", "")
    kwargs = dict(to="a@example.test", subject="S", html="<p>h</p>", text="h",
                  sender_email="reservas@albirconfort.es", sender_name="Albir",
                  reply_to="info@albirconfort.es", tags=["avantia", "avantia-1"],
                  unsubscribe_url="https://h.test/u/t")
    with pytest.raises(brevo_mail.BrevoMailError, match="BREVO_API_KEY"):
        brevo_mail.send_email(**kwargs)
    monkeypatch.setattr(settings, "brevo_api_key", "secret-key")
    calls = []

    def answer(status, body):
        def post(url, headers, json, timeout):
            calls.append((url, headers, json))
            return httpx.Response(status, json=body, request=httpx.Request("POST", url))
        return post

    monkeypatch.setattr(httpx, "post", answer(201, {"messageId": "<m1>"}))
    assert brevo_mail.send_email(**kwargs) == "<m1>"
    url, headers, payload = calls[-1]
    assert url == "https://api.brevo.com/v3/smtp/email" and headers["api-key"] == "secret-key"
    assert payload["to"] == [{"email": "a@example.test"}] and payload["tags"] == kwargs["tags"]
    assert payload["replyTo"]["email"] == "info@albirconfort.es"
    assert payload["headers"]["List-Unsubscribe"] == "<https://h.test/u/t>"
    monkeypatch.setattr(httpx, "post", answer(400, {"message": "invalid email"}))
    with pytest.raises(brevo_mail.BrevoMailError) as bad:
        brevo_mail.send_email(**kwargs)
    assert bad.value.permanent and "invalid email" in str(bad.value)
    monkeypatch.setattr(httpx, "post", answer(401, {"message": "Key not found"}))
    with pytest.raises(brevo_mail.BrevoMailError) as key:
        brevo_mail.send_email(**kwargs)
    assert not key.value.permanent and "secret-key" not in str(key.value)


def test_email_layout_holds_in_outlook(client):
    campaign = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    html = client.post(f"/api/campaigns/{campaign['id']}/preview", json={
        "content": campaign["content"], "offer": campaign["offer"], "language": "es",
    }).json()["html"]
    # A fixed 600px frame only Outlook reads, and a button painted by its table cell.
    assert '<!--[if mso]><table role="presentation" width="600"' in html
    assert html.count("<!--[if mso]>") == 2
    assert 'bgcolor="#275A84"' in html and "padding:14px 28px\">" in html


def test_test_emails_are_listed_with_their_events(client, data):
    from datetime import UTC, datetime

    from app.models import MailingEvent

    campaign = client.post("/api/campaigns", json={"filters": FILTERS}).json()

    def add(message, event, minute, url=None):
        data.add(MailingEvent(
            dedupe_key=f"{message}-{event}-{minute}", campaign_id=campaign["id"],
            email="toni@albirconfort.es", event=event, url=url, test=True,
            message_id=message, occurred_at=datetime(2026, 12, 10, 12, minute, tzinfo=UTC),
        ))

    add("<a>", "delivered", 0)
    add("<a>", "opened", 4)
    add("<b>", "delivered", 10)
    add("<b>", "click", 11, "https://albirconfort-holidays.com/")
    data.commit()
    brevo = client.get(f"/api/campaigns/{campaign['id']}").json()["brevo"]
    assert brevo["last_event_at"] is None  # Tests are not the campaign's results.
    newest, oldest = brevo["tests"]
    assert newest["events"] == ["delivered", "click"] and newest["outcome"] == "click"
    assert newest["links"] == ["https://albirconfort-holidays.com/"]
    assert oldest["outcome"] == "opened" and oldest["links"] == []


def test_listed_personal_address_can_get_tests(client, data, monkeypatch):
    from app import campaigns_api

    settings = get_settings()
    monkeypatch.setattr(settings, "brevo_api_key", "brevo-key")
    monkeypatch.setattr(settings, "smtp_from", "reservas@albirconfort.es")
    sent = []
    monkeypatch.setattr(campaigns_api, "send_email", lambda **kw: sent.append(kw) or "<t>")
    campaign = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    payload = {"content": campaign["content"], "offer": campaign["offer"], "language": "es"}
    url = f"/api/campaigns/{campaign['id']}/test-send"
    refused = client.post(url, json={**payload, "to": "Equipo.Test@gmail.com"})
    assert refused.status_code == 400 and "CAMPAIGN_TEST_ADDRESSES" in refused.json()["detail"]
    monkeypatch.setattr(settings, "campaign_test_addresses", "equipo.test@gmail.com")
    response = client.post(url, json={**payload, "to": "Equipo.Test@gmail.com"})
    assert response.status_code == 200, response.text
    assert sent[-1]["to"] == "Equipo.Test@gmail.com"
    # Only that exact address: the rest of Gmail stays refused.
    assert client.post(url, json={**payload, "to": "otro@gmail.com"}).status_code == 400
    assert not [item for item in sent if item["to"] == "otro@gmail.com"]


def test_example_guest_can_be_changed_to_see_each_variable(client):
    campaign = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    content = {"es": {**campaign["content"]["es"],
                      "body": "{alojamiento} | {ultima_estancia} | {estancias} | {mes_habitual}"},
               "en": campaign["content"]["en"]}
    url = f"/api/campaigns/{campaign['id']}/preview"
    body = {"content": content, "offer": campaign["offer"], "language": "es"}
    page = client.post(url, json={**body, "sample": {
        "first_name": "Marta", "last_property_name": "Casa Azul",
        "last_stay_start": "2024-03-10", "stays": 5, "months": [3, 7, 3, 13],
    }}).json()["html"]
    assert "Hola, Marta:" in page
    assert "Casa Azul | marzo de 2024 | 5 | marzo y julio" in page
    # Without a name or an apartment: the greeting and wording without them.
    page = client.post(url, json={**body, "sample": {
        "first_name": "", "last_property_name": "",
    }}).json()["html"]
    assert "Hola, Ana" not in page and "Apartamento de ejemplo" not in page


def test_example_guest_can_stay_in_one_of_our_apartments(client):
    campaign = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    assert [item["name"] for item in campaign["apartments"]] == ["Casa P1", "Casa P2"]
    url = f"/api/campaigns/{campaign['id']}/preview"
    # 4-7 July: P1 is taken, P2 is free.
    body = {"content": campaign["content"], "offer": campaign["offer"], "language": "es",
            "windows": [{"start": "2026-07-04", "end": "2026-07-07"}]}
    page = client.post(url, json={**body, "sample": {"last_property_id": "P2"}}).json()
    assert "Casa P2" in page["html"] and page["windows"][0]["own_free"] is True
    page = client.post(url, json={**body, "sample": {"last_property_id": "P1"}}).json()
    assert not any(item["own_free"] for item in page["windows"])
    unknown = client.post(url, json={**body, "sample": {"last_property_id": "G1"}})
    assert unknown.status_code == 400  # A garage is not an apartment.


def test_proposed_texts_do_not_name_the_apartment():
    from app.campaigns import TEMPLATES, VARIABLES

    assert "alojamiento" not in VARIABLES
    for template in TEMPLATES.values():
        for fields in template["content"].values():
            assert "{alojamiento}" not in "".join(fields.values())
    assert "recibirte en nuestros apartamentos en {ultima_estancia}" in (
        TEMPLATES["escape"]["content"]["es"]["body"]
    )


def test_names_in_capitals_are_written_as_names(client):
    from app.campaigns import proper_name

    assert proper_name("VLADIMIR") == "Vladimir"
    assert proper_name("MARIA JOSÉ") == "Maria José"
    assert proper_name("JEAN-PIERRE") == "Jean-Pierre"
    assert proper_name("O'NEIL") == "O'Neil"
    assert proper_name("ØYVIND") == "Øyvind"
    assert proper_name("ana") == "Ana"
    assert proper_name("McDonald") == "McDonald"  # Already written by hand: kept.
    assert proper_name(None) == ""

    campaign = client.post("/api/campaigns", json={"filters": FILTERS}).json()
    page = client.post(f"/api/campaigns/{campaign['id']}/preview", json={
        "content": campaign["content"], "offer": campaign["offer"], "language": "en",
        "sample": {"first_name": "VLADIMIR"},
    }).json()
    assert "Dear Vladimir," in page["text"] and "VLADIMIR" not in page["html"]


def test_a_campaign_without_dates_can_be_sent(client, data, monkeypatch):
    campaign, sent = _ready_to_send(client, data, monkeypatch)
    client.patch(f"/api/campaigns/{campaign['id']}", json={"windows": []})
    preview = client.get(f"/api/campaigns/{campaign['id']}/preview").json()
    assert preview["windows"] == [] and preview["warnings"] == []
    pending = client.get(f"/api/campaigns/{campaign['id']}").json()["send"]["pending"]
    response = client.post(f"/api/campaigns/{campaign['id']}/send", json={"expected": pending})
    assert response.status_code == 200, response.text


def _lot(client, campaign_id, size, at):
    return client.post(f"/api/campaigns/{campaign_id}/lots",
                       json={"size": size, "at": at.isoformat()})


def test_lots_split_the_audience_and_go_at_their_time(client, data, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app import campaign_send
    from app.models import AuditEvent, Job, MailingSendLot

    campaign, sent = _ready_to_send(client, data, monkeypatch)
    url = f"/api/campaigns/{campaign['id']}"
    included = client.get(url).json()["send"]["pending"]
    assert included >= 3
    now = datetime.now(UTC)
    first = _lot(client, campaign["id"], 1, now)
    assert first.status_code == 200, first.text
    tomorrow = now + timedelta(days=1)
    detail = _lot(client, campaign["id"], 1, tomorrow).json()
    assert detail["status"] == "scheduled"
    assert detail["send"]["unscheduled"] == included - 2
    lots = detail["send"]["lots"]
    assert [lot["status"] for lot in lots] == ["scheduled", "scheduled"]
    # Each lot names who it will take, in the audience's order, without overlapping.
    assert len(lots[0]["names"]) == 1 and lots[0]["names"] != lots[1]["names"]
    # More than is left, a time in the past or a non-admin: refused.
    assert _lot(client, campaign["id"], included, tomorrow).status_code == 400
    assert _lot(client, campaign["id"], 1, now - timedelta(hours=1)).status_code == 400
    # What was reviewed is what goes: no edits, no sending everybody at once.
    assert client.patch(url, json={"name": "Otra"}).status_code == 409
    assert client.post(f"{url}/send", json={"expected": included}).status_code == 400
    jobs = data.scalars(select(Job).where(Job.key.like("campaign-lot:%"))).all()
    assert sorted(job.payload["lot_id"] for job in jobs) == [lots[0]["id"], lots[1]["id"]]
    later = next(job for job in jobs if job.payload["lot_id"] == lots[1]["id"])
    run_at = later.run_at if later.run_at.tzinfo else later.run_at.replace(tzinfo=UTC)
    assert abs((run_at - tomorrow).total_seconds()) < 1
    assert not sent

    campaign_send.run_batch(data, campaign["id"], lots[0]["id"])
    data.expire_all()
    assert [item["to"] for item in sent] and len(sent) == 1
    detail = client.get(url).json()
    assert detail["status"] == "scheduled" and detail["send"]["sent"] == 1
    assert detail["send"]["lots"][0]["status"] == "done"
    assert detail["send"]["lots"][0]["sent"] == 1
    assert client.patch(url, json={"name": "Otra"}).status_code == 409
    # The same job running twice sends nobody again.
    campaign_send.run_batch(data, campaign["id"], lots[0]["id"])
    assert len(sent) == 1

    campaign_send.run_batch(data, campaign["id"], lots[1]["id"])
    data.expire_all()
    assert len(sent) == 2 and sent[0]["to"] != sent[1]["to"]
    detail = client.get(url).json()
    # Nothing else is scheduled: the rest waits for a decision.
    assert detail["status"] == "paused" and detail["send"]["pending"] == included - 2
    assert data.scalar(select(func.count()).select_from(MailingRecipient).where(
        MailingRecipient.lot_id == lots[1]["id"])) == 1
    assert data.get(MailingSendLot, lots[1]["id"]).finished_at is not None
    assert data.scalar(select(AuditEvent).where(AuditEvent.action == "campaign.lot_scheduled"))


def test_cancelling_every_lot_unlocks_the_campaign(client, data, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app import campaign_send

    campaign, sent = _ready_to_send(client, data, monkeypatch)
    url = f"/api/campaigns/{campaign['id']}"
    at = datetime.now(UTC) + timedelta(hours=2)
    lot = _lot(client, campaign["id"], 2, at).json()["send"]["lots"][0]
    data.scalar(select(User).where(User.username == "operator")).role = "operator"
    data.commit()
    assert _lot(client, campaign["id"], 1, at).status_code == 403
    # Any operator can call a lot off.
    detail = client.delete(f"{url}/lots/{lot['id']}").json()
    assert detail["status"] == "draft"
    assert detail["send"]["lots"][0]["status"] == "cancelled"
    assert client.patch(url, json={"name": "Otra"}).status_code == 200
    assert client.delete(f"{url}/lots/{lot['id']}").status_code == 400
    # The cancelled lot's job finds nothing to do.
    campaign_send.run_batch(data, campaign["id"], lot["id"])
    assert not sent


def test_a_pause_or_sending_switched_off_cancels_the_waiting_lots(client, data, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app import campaign_send
    from app.models import Notification

    campaign, sent = _ready_to_send(client, data, monkeypatch)
    url = f"/api/campaigns/{campaign['id']}"
    now = datetime.now(UTC)
    first = _lot(client, campaign["id"], 1, now).json()["send"]["lots"][0]
    _lot(client, campaign["id"], 1, now + timedelta(days=1))
    monkeypatch.setattr(get_settings(), "campaign_sending_enabled", False)
    campaign_send.run_batch(data, campaign["id"], first["id"])
    data.expire_all()
    assert not sent
    detail = client.get(url).json()
    assert detail["status"] == "paused" and "desactivado" in detail["send"]["error"]
    assert [lot["status"] for lot in detail["send"]["lots"]] == ["stopped", "cancelled"]
    notice = data.scalar(select(Notification).where(Notification.kind == "campaign.send_paused"))
    assert notice is not None and "1 lotes programados" in notice.body

    # A pause in the middle of a lot cancels the next one too.
    monkeypatch.setattr(get_settings(), "campaign_sending_enabled", True)
    monkeypatch.setattr(get_settings(), "campaign_send_per_minute", 1)
    going = next(lot for lot in _lot(client, campaign["id"], 2, now).json()["send"]["lots"]
                 if lot["status"] == "scheduled")
    lots = _lot(client, campaign["id"], 1, now + timedelta(days=1)).json()["send"]["lots"]
    after = next(lot for lot in lots
                 if lot["status"] == "scheduled" and lot["id"] != going["id"])
    campaign_send.run_batch(data, campaign["id"], going["id"])
    assert len(sent) == 1
    detail = client.post(f"{url}/pause").json()
    assert detail["status"] == "paused"
    status = {lot["id"]: lot["status"] for lot in detail["send"]["lots"]}
    assert status[going["id"]] == "stopped" and status[after["id"]] == "cancelled"
    campaign_send.run_batch(data, campaign["id"])
    assert len(sent) == 1


def test_a_lot_waits_while_the_previous_one_is_still_going(client, data, monkeypatch):
    from datetime import UTC, datetime

    from app import campaign_send
    from app.models import Job

    campaign, sent = _ready_to_send(client, data, monkeypatch)
    monkeypatch.setattr(get_settings(), "campaign_send_per_minute", 1)
    url = f"/api/campaigns/{campaign['id']}"
    now = datetime.now(UTC)
    first = _lot(client, campaign["id"], 2, now).json()["send"]["lots"][0]
    second = _lot(client, campaign["id"], 1, now).json()["send"]["lots"][1]
    campaign_send.run_batch(data, campaign["id"], first["id"])
    assert len(sent) == 1
    assert client.get(url).json()["send"]["unscheduled"] == \
        client.get(url).json()["send"]["pending"] - 2
    campaign_send.run_batch(data, campaign["id"], second["id"])
    assert len(sent) == 1
    assert data.scalar(select(func.count()).select_from(Job).where(
        Job.key.like(f"campaign-lot:{second['id']}:%"))) == 2
    campaign_send.run_batch(data, campaign["id"])
    data.expire_all()
    assert len(sent) == 2 and client.get(url).json()["status"] == "scheduled"
    campaign_send.run_batch(data, campaign["id"], second["id"])
    data.expire_all()
    assert len(sent) == 3
    lots = client.get(url).json()["send"]["lots"]
    assert [lot["sent"] for lot in lots] == [2, 1]
