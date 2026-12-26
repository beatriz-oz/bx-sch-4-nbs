"""Changing an appointment: the client (48h rule, free times only) and the studio (any time)."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from bx_sch_4_nbs.config import settings
from bx_sch_4_nbs.database.models import Appointment, BookedSlot, User
from bx_sch_4_nbs.database.queries.prices import calculate_price
from bx_sch_4_nbs.database.types import AppointmentStatus, NailArtLevel, NailSize, Service
from bx_sch_4_nbs.helpers.common import to_studio_time
from bx_sch_4_nbs.helpers.security import required_email
from tests.helpers import Headers, MakeAppointment, MakeUser, Outbox, api_time, auth, detail_of, studio_time


def details(scheduled_at: datetime, **changes: Any) -> dict[str, Any]:
    return {
        "scheduled_at": api_time(scheduled_at),
        "service": "Application",
        "nail_size": "M",
        "nail_art_level": "Level 1",
        "broken_nails": 0,
        "has_other_professional_nails": False,
        **changes,
    }


@pytest.fixture
def far(ana: User, open_days: list[date], now: datetime, make_appointment: MakeAppointment) -> Appointment:
    """Ana's application in two months, already reminded and confirmed."""
    return make_appointment(
        ana,
        studio_time(open_days[0], 14),
        service=Service.APPLICATION,
        reminder_sent_at=now,
        attendance_confirmed_at=now,
    )


@pytest.fixture
def soon(ana: User, now: datetime, make_appointment: MakeAppointment) -> Appointment:
    """Ana's application in 30 hours: too late for her to change it."""
    return make_appointment(ana, (now + timedelta(hours=30)).replace(second=0), service=Service.APPLICATION)


# --- the client ---


def test_the_client_moves_her_appointment(
    client: TestClient,
    session: Session,
    far: Appointment,
    ana_auth: Headers,
    open_days: list[date],
    outbox: Outbox,
) -> None:
    old_time, new_time = far.scheduled_at, studio_time(open_days[1], 10)
    detail_of(client.put(f"/v1/appointments/{far.id}", headers=ana_auth, json=details(new_time)))

    assert far.scheduled_at == new_time
    assert session.get(BookedSlot, old_time) is None
    new_slot = session.get(BookedSlot, new_time)
    assert new_slot is not None
    assert new_slot.appointment_id == far.id
    # The reminder and the confirmation start again.
    assert far.reminder_sent_at is None
    assert far.attendance_confirmed_at is None
    assert outbox.recipients == [settings.studio_notification_email]


def test_other_details_at_the_same_time_change_the_price(
    client: TestClient, session: Session, far: Appointment, ana_auth: Headers, outbox: Outbox
) -> None:
    body = details(far.scheduled_at, nail_size="L", nail_art_level="Level 2")
    detail = detail_of(client.put(f"/v1/appointments/{far.id}", headers=ana_auth, json=body))
    expected = calculate_price(
        session, service=Service.APPLICATION, nail_size=NailSize.LARGE, nail_art_level=NailArtLevel.LEVEL_2
    )
    assert Decimal(detail["appointment"]["estimated_price"]) == expected
    assert outbox.recipients == [settings.studio_notification_email]


def test_very_long_nails_only_fit_the_first_or_last_time(
    client: TestClient, far: Appointment, ana_auth: Headers, open_days: list[date]
) -> None:
    url = f"/v1/appointments/{far.id}"
    middle = details(far.scheduled_at, nail_size="XL")
    assert client.put(url, headers=ana_auth, json=middle).status_code == 409
    first = details(studio_time(open_days[0], 10), nail_size="XL")
    detail_of(client.put(url, headers=ana_auth, json=first))


def test_a_booked_time_is_refused_and_nothing_changes(
    client: TestClient,
    far: Appointment,
    ana_auth: Headers,
    make_user: MakeUser,
    make_appointment: MakeAppointment,
    open_days: list[date],
) -> None:
    old_time, taken = far.scheduled_at, studio_time(open_days[1], 10)
    make_appointment(make_user("Bia"), taken, service=Service.APPLICATION)
    assert client.put(f"/v1/appointments/{far.id}", headers=ana_auth, json=details(taken)).status_code == 409
    assert far.scheduled_at == old_time


def test_someone_elses_appointment_is_not_found(
    client: TestClient, far: Appointment, make_user: MakeUser, open_days: list[date]
) -> None:
    body = details(studio_time(open_days[1], 10))
    response = client.put(f"/v1/appointments/{far.id}", headers=auth(make_user("Bia")), json=body)
    assert response.status_code == 404


def test_less_than_48_hours_before_is_too_late(
    client: TestClient, soon: Appointment, ana_auth: Headers, open_days: list[date]
) -> None:
    body = details(studio_time(open_days[1], 10))
    assert "48" in detail_of(client.put(f"/v1/appointments/{soon.id}", headers=ana_auth, json=body), 409)


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"service": Service.APPLICATION, "status": AppointmentStatus.CANCELLED}, id="cancelled"),
        pytest.param({"service": Service.OTHER, "notes": "Nail repair"}, id="arranged by the studio"),
    ],
)
def test_appointments_the_client_cannot_change(
    client: TestClient,
    ana: User,
    ana_auth: Headers,
    make_appointment: MakeAppointment,
    open_days: list[date],
    fields: dict[str, Any],
) -> None:
    appointment = make_appointment(ana, studio_time(open_days[2], 17), **fields)
    body = details(studio_time(open_days[1], 10))
    assert client.put(f"/v1/appointments/{appointment.id}", headers=ana_auth, json=body).status_code == 409
    [listed] = detail_of(client.get("/v1/appointments", headers=ana_auth))
    assert listed["can_change"] is False


def test_can_change_follows_the_48_hour_rule(
    client: TestClient, far: Appointment, soon: Appointment, ana_auth: Headers
) -> None:
    listed = detail_of(client.get("/v1/appointments", headers=ana_auth))
    assert {item["id"]: item["can_change"] for item in listed} == {far.id: True, soon.id: False}


# --- the studio ---


def studio_details(scheduled_at: datetime, **changes: Any) -> dict[str, Any]:
    return details(scheduled_at, **{"estimated_price": "45.00", "notes": None, **changes})


@pytest.fixture
def monday_noon(now: datetime) -> datetime:
    """A Monday at 12:00 (closed for clients), at least 3 days from now."""
    day = to_studio_time(now).date() + timedelta(days=3)
    return studio_time(day + timedelta(days=-day.weekday() % 7), 12)


def test_the_studio_moves_any_appointment_to_any_time(
    client: TestClient, ana: User, soon: Appointment, admin_auth: Headers, monday_noon: datetime, outbox: Outbox
) -> None:
    url = f"/v1/admin/appointments/{soon.id}"
    detail_of(client.put(url, headers=admin_auth, json=studio_details(monday_noon, notes="Moved by phone")))
    assert soon.scheduled_at == monday_noon
    assert soon.estimated_price == Decimal(45)
    assert soon.notes == "Moved by phone"
    assert outbox.recipients == [required_email(ana.email_encrypted)]


def test_changing_only_the_price_sends_no_email(
    client: TestClient, soon: Appointment, admin_auth: Headers, outbox: Outbox
) -> None:
    body = studio_details(soon.scheduled_at, estimated_price="50.00")
    detail_of(client.put(f"/v1/admin/appointments/{soon.id}", headers=admin_auth, json=body))
    assert soon.estimated_price == Decimal(50)
    assert outbox == []


def test_the_studio_cannot_use_a_booked_time(
    client: TestClient, far: Appointment, soon: Appointment, admin_auth: Headers
) -> None:
    body = studio_details(far.scheduled_at)
    assert client.put(f"/v1/admin/appointments/{soon.id}", headers=admin_auth, json=body).status_code == 409


def test_moving_into_the_next_hours_confirms_the_attendance(
    client: TestClient, soon: Appointment, admin_auth: Headers, now: datetime, outbox: Outbox
) -> None:
    body = studio_details((now + timedelta(hours=3)).replace(second=0))
    detail_of(client.put(f"/v1/admin/appointments/{soon.id}", headers=admin_auth, json=body))
    assert soon.attendance_confirmed_at is not None
    assert outbox == []


def test_an_appointment_without_its_booked_time_can_still_be_moved_and_cancelled(
    client: TestClient, session: Session, soon: Appointment, admin_auth: Headers, monday_noon: datetime
) -> None:
    session.delete(session.get_one(BookedSlot, soon.scheduled_at))
    session.commit()
    url = f"/v1/admin/appointments/{soon.id}"
    detail_of(client.put(url, headers=admin_auth, json=studio_details(monday_noon)))
    session.delete(session.get_one(BookedSlot, monday_noon))
    session.commit()
    detail_of(client.post(f"{url}/cancel", headers=admin_auth, json={}))
    assert soon.status == AppointmentStatus.CANCELLED


def test_a_completed_appointment_is_refused(
    client: TestClient,
    ana: User,
    admin_auth: Headers,
    make_appointment: MakeAppointment,
    now: datetime,
    monday_noon: datetime,
) -> None:
    done = make_appointment(ana, now - timedelta(days=3), status=AppointmentStatus.COMPLETED)
    url = f"/v1/admin/appointments/{done.id}"
    assert client.put(url, headers=admin_auth, json=studio_details(monday_noon)).status_code == 409


def test_studio_errors(
    client: TestClient, soon: Appointment, admin_auth: Headers, ana_auth: Headers, monday_noon: datetime
) -> None:
    url, body = f"/v1/admin/appointments/{soon.id}", studio_details(monday_noon)
    assert client.put(url, headers=ana_auth, json={}).status_code == 403
    assert client.put("/v1/admin/appointments/999999", headers=admin_auth, json=body).status_code == 404
    undescribed = {**body, "service": "Other", "nail_size": None, "nail_art_level": None}
    assert client.put(url, headers=admin_auth, json=undescribed).status_code == 422
