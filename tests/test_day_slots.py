"""The times of one specific day, when they differ from the default ones (PUT /admin/day-slots)."""

from datetime import date, time, timedelta

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlmodel import Session

from bx_sch_4_nbs.config import settings
from bx_sch_4_nbs.database.models import User
from bx_sch_4_nbs.database.queries import availability, day_slots
from bx_sch_4_nbs.database.types import AppointmentStatus, NailSize, Service
from bx_sch_4_nbs.helpers.common import to_studio_time, utc_now
from tests.helpers import Headers, MakeAppointment, detail_of, studio_time

CUSTOM = [time(10), time(14), time(16)]
DEFAULT = settings.appointment_slots


def set_slots(client: TestClient, day: date, times: list[str], headers: Headers | None) -> Response:
    return client.put("/v1/admin/day-slots", headers=headers, json={"day": str(day), "slot_times": times})


def close(client: TestClient, day: date, slot_time: str, headers: Headers) -> Response:
    body = {"day": str(day), "slot_time": slot_time, "is_open": False}
    return client.put("/v1/admin/schedule-exceptions", headers=headers, json=body)


def free(session: Session, day: date, size: NailSize | None = None) -> list[time]:
    slots = availability.available_slots(session, day.year, day.month, size)
    return [to_studio_time(slot).time() for slot in slots if to_studio_time(slot).date() == day]


@pytest.fixture
def custom_day(client: TestClient, open_days: list[date], admin_auth: Headers) -> date:
    """A day with its own times: 10:00, 14:00 and 16:00 (sent out of order)."""
    response = set_slots(client, open_days[0], ["16:00", "10:00", "14:00"], admin_auth)
    assert detail_of(response) == ["10:00:00", "14:00:00", "16:00:00"]
    assert response.json().get("warning") is None
    return open_days[0]


@pytest.fixture
def default_day(open_days: list[date]) -> date:
    return open_days[1]


@pytest.mark.parametrize("times", [["10:00", "10:00"], ["10:10"], ["23:00"]], ids=["repeated", "not :15", "too late"])
def test_invalid_times(client: TestClient, open_days: list[date], admin_auth: Headers, times: list[str]) -> None:
    assert set_slots(client, open_days[0], times, admin_auth).status_code == 422


def test_past_days_and_access(client: TestClient, open_days: list[date], admin_auth: Headers) -> None:
    yesterday = to_studio_time(utc_now()).date() - timedelta(days=1)
    assert set_slots(client, yesterday, ["10:00"], admin_auth).status_code == 422
    assert set_slots(client, open_days[0], ["10:00"], None).status_code == 401


def test_clients_see_the_times_of_each_day(session: Session, custom_day: date, default_day: date) -> None:
    assert free(session, custom_day) == CUSTOM
    assert free(session, custom_day, NailSize.MEDIUM) == CUSTOM
    assert free(session, default_day) == DEFAULT


def test_very_long_nails_get_the_first_and_last_time_of_the_day(
    session: Session, custom_day: date, default_day: date
) -> None:
    assert free(session, custom_day, NailSize.XLARGE) == [time(10), time(16)]
    assert free(session, default_day, NailSize.XXLARGE) == [DEFAULT[0], DEFAULT[-1]]


def test_closing_a_time_follows_the_times_of_the_day(
    client: TestClient, session: Session, custom_day: date, default_day: date, admin_auth: Headers
) -> None:
    assert close(client, custom_day, "17:00", admin_auth).status_code == 422
    assert close(client, custom_day, "16:00", admin_auth).status_code == 200
    assert free(session, custom_day) == CUSTOM[:2]
    assert close(client, default_day, "17:00", admin_auth).status_code == 200


def test_the_agenda_marks_the_day(client: TestClient, custom_day: date, default_day: date, admin_auth: Headers) -> None:
    params = {"year": custom_day.year, "month": custom_day.month}
    detail = detail_of(client.get("/v1/admin/agenda", headers=admin_auth, params=params))
    days = {day["day"]: day for day in detail["days"]}
    assert days[str(custom_day)]["custom_times"] is True
    assert [slot["time"] for slot in days[str(custom_day)]["slots"]] == ["10:00:00", "14:00:00", "16:00:00"]
    assert days[str(default_day)]["custom_times"] is False


def test_removing_a_booked_time_warns_and_keeps_the_appointment(
    client: TestClient, ana: User, custom_day: date, make_appointment: MakeAppointment, admin_auth: Headers
) -> None:
    appointment = make_appointment(ana, studio_time(custom_day, 14), service=Service.APPLICATION)
    response = set_slots(client, custom_day, ["10:00", "15:00"], admin_auth)
    assert response.status_code == 200
    assert response.json()["warning"]
    assert appointment.status == AppointmentStatus.SCHEDULED


def test_no_times_means_back_to_the_default(
    client: TestClient, session: Session, custom_day: date, admin_auth: Headers
) -> None:
    detail = detail_of(set_slots(client, custom_day, [], admin_auth))
    assert detail == [slot.isoformat() for slot in DEFAULT]
    assert day_slots.slots_for_day(session, custom_day) == DEFAULT
