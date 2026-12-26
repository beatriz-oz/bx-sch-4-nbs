"""Times that overlap an appointment: closed for the clients, a warning for the studio."""

from datetime import date, datetime, time
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlmodel import Session, select

from bx_sch_4_nbs.config import settings
from bx_sch_4_nbs.database.models import Appointment, User
from bx_sch_4_nbs.database.queries import availability
from bx_sch_4_nbs.database.types import AppointmentStatus, Service
from bx_sch_4_nbs.helpers.common import to_studio_time
from tests.helpers import Headers, MakeAppointment, detail_of, studio_time


@pytest.fixture
def day(open_days: list[date]) -> date:
    assert settings.appointment_slots == [time(10), time(14), time(17)], "These tests expect the default times."
    return open_days[0]


# --- closed for the clients ---


@pytest.mark.parametrize(
    ("hour", "minute", "fields", "open_hours"),
    [
        pytest.param(11, 0, {}, [14, 17], id="11:00 closes 10:00"),
        pytest.param(13, 0, {}, [10, 17], id="13:00 closes 14:00"),
        pytest.param(15, 0, {}, [10], id="15:00 closes 14:00 and 17:00"),
        # A client's booking is taken to last 3h: one at 10:00 would run until 13:00.
        pytest.param(12, 30, {"service": Service.REMOVAL}, [14, 17], id="a 1h removal at 12:30 closes 10:00"),
        pytest.param(11, 0, {"status": AppointmentStatus.CANCELLED}, [10, 14, 17], id="cancelled closes nothing"),
        pytest.param(
            7, 0, {"service": Service.TRADING, "duration_minutes": 240}, [14, 17], id="a 4h trade at 7:00 closes 10:00"
        ),
    ],
)
def test_times_closed_for_clients(
    session: Session,
    ana: User,
    day: date,
    make_appointment: MakeAppointment,
    hour: int,
    minute: int,
    fields: dict[str, Any],
    open_hours: list[int],
) -> None:
    make_appointment(ana, studio_time(day, hour, minute), **{"service": Service.APPLICATION, **fields})
    slots = [to_studio_time(slot) for slot in availability.available_slots(session, day.year, day.month)]
    assert [slot.hour for slot in slots if slot.date() == day] == open_hours


def test_the_agenda_marks_them(
    client: TestClient, session: Session, ana: User, day: date, make_appointment: MakeAppointment, admin_auth: Headers
) -> None:
    make_appointment(ana, studio_time(day, 15), service=Service.APPLICATION)
    assert not availability.is_slot_available(session, studio_time(day, 17), None)

    params = {"year": day.year, "month": day.month}
    days = detail_of(client.get("/v1/admin/agenda", params=params, headers=admin_auth))["days"]
    [slots] = [item["slots"] for item in days if item["day"] == str(day)]
    assert [slot["is_overlapped"] for slot in slots] == [False, True, True]
    # Overlapped is not the same as booked or closed by the studio.
    assert [slot["is_booked"] for slot in slots] == [False, False, False]
    assert [slot["is_open"] for slot in slots] == [True, True, True]


# --- a warning for the studio ---


@pytest.fixture
def at14(ana: User, day: date, make_appointment: MakeAppointment) -> Appointment:
    """Ana's application from 14:00 to 17:00."""
    return make_appointment(ana, studio_time(day, 14), service=Service.APPLICATION)


def details(day: date, hour: int, **changes: Any) -> dict[str, Any]:
    return {
        "scheduled_at": datetime.combine(day, time(hour)).isoformat(),
        "service": "Application",
        "nail_size": "M",
        "nail_art_level": "Level 1",
        "estimated_price": "40.00",
        **changes,
    }


def book(client: TestClient, headers: Headers, user: User, day: date, hour: int, **changes: Any) -> Response:
    body = {**details(day, hour, **changes), "user_id": user.id}
    return client.post("/v1/admin/appointments", json=body, headers=headers)


def test_booking_over_another_asks_to_confirm(
    client: TestClient, session: Session, ana: User, day: date, at14: Appointment, admin_auth: Headers
) -> None:
    warning = detail_of(book(client, admin_auth, ana, day, 13), 409)
    assert warning["code"] == "overlap"
    assert warning["appointments"] == [
        {"id": at14.id, "time": "14:00", "end": "17:00", "client": "Ana", "service": "Application"}
    ]
    assert session.exec(select(Appointment)).all() == [at14]
    assert book(client, admin_auth, ana, day, 13, confirm_overlap=True).status_code == 201


@pytest.mark.usefixtures("at14")
def test_the_exact_same_time_is_booked_and_not_an_overlap(
    client: TestClient, ana: User, day: date, admin_auth: Headers
) -> None:
    assert isinstance(detail_of(book(client, admin_auth, ana, day, 14), 409), str)


@pytest.mark.usefixtures("at14")
def test_times_that_only_touch_do_not_overlap(client: TestClient, ana: User, day: date, admin_auth: Headers) -> None:
    # The 14:00 ends at 17:00.
    assert book(client, admin_auth, ana, day, 17).status_code == 201
    # A 1h removal is over long before 14:00.
    removal = {"service": "Removal", "nail_size": None, "nail_art_level": None}
    assert book(client, admin_auth, ana, day, 13, **removal).status_code == 201


def test_changes_warn_only_about_a_new_time(
    client: TestClient,
    ana: User,
    day: date,
    at14: Appointment,
    make_appointment: MakeAppointment,
    admin_auth: Headers,
) -> None:
    at13 = make_appointment(ana, studio_time(day, 13), service=Service.APPLICATION)
    make_appointment(ana, studio_time(day, 17), service=Service.APPLICATION)

    notes_only = details(day, 13, notes="only the notes")
    detail_of(client.put(f"/v1/admin/appointments/{at13.id}", json=notes_only, headers=admin_auth))

    url = f"/v1/admin/appointments/{at14.id}"
    warning = detail_of(client.put(url, json=details(day, 15), headers=admin_auth), 409)
    assert warning["code"] == "overlap"
    # The others, not itself.
    assert [item["time"] for item in warning["appointments"]] == ["13:00", "17:00"]
    detail_of(client.put(url, json=details(day, 15, confirm_overlap=True), headers=admin_auth))
