"""The studio's opening hours agenda (GET /admin/agenda). March 2031: Monday 3, Tuesday 4, Saturday 8."""

from datetime import date, datetime, time
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from bx_sch_4_nbs.database.models import PublishedMonth, ScheduleException, User
from bx_sch_4_nbs.database.types import AppointmentStatus
from tests.helpers import Headers, MakeAppointment, detail_of

URL = "/v1/admin/agenda"
MARCH = {"year": 2031, "month": 3}
ALL_FREE = {"10:00": (True, False), "14:00": (True, False), "17:00": (True, False)}
ALL_CLOSED = {"10:00": (False, False), "14:00": (False, False), "17:00": (False, False)}


@pytest.fixture(autouse=True)
def march(session: Session, ana: User, make_appointment: MakeAppointment) -> None:
    session.add(ScheduleException(day=date(2031, 3, 4), slot_time=time(14), is_open=False))
    session.add(ScheduleException(day=date(2031, 3, 8), slot_time=None, is_open=True))
    session.add(ScheduleException(day=date(2031, 3, 3), slot_time=None, is_open=True))
    make_appointment(ana, datetime(2031, 3, 5, 10))


def agenda(client: TestClient, headers: Headers, month: int = 3) -> dict[str, Any]:
    return detail_of(client.get(URL, params={"year": 2031, "month": month}, headers=headers))


def slots_by_day(detail: dict[str, Any]) -> dict[str, dict[str, tuple[bool, bool]]]:
    """day -> time -> (open, booked)"""
    return {
        day["day"]: {slot["time"][:5]: (slot["is_open"], slot["is_booked"]) for slot in day["slots"]}
        for day in detail["days"]
    }


def test_every_day_of_the_month_has_the_three_slots(client: TestClient, admin_auth: Headers) -> None:
    days = slots_by_day(agenda(client, admin_auth))
    assert len(days) == 31
    assert all(len(slots) == 3 for slots in days.values())


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        pytest.param("2031-03-11", ALL_FREE, id="a usual Tuesday is open"),
        pytest.param("2031-03-04", {**ALL_FREE, "14:00": (False, False)}, id="one time closed by the studio"),
        pytest.param("2031-03-08", ALL_FREE, id="a Saturday opened by the studio"),
        pytest.param("2031-03-09", ALL_CLOSED, id="Sundays are closed"),
        pytest.param("2031-03-03", ALL_FREE, id="a Monday opened by the studio"),
        pytest.param("2031-03-10", ALL_CLOSED, id="Mondays are closed"),
        pytest.param("2031-03-05", {**ALL_FREE, "10:00": (True, True)}, id="a booked time"),
    ],
)
def test_open_and_booked_times(client: TestClient, admin_auth: Headers, day: str, expected: dict[str, Any]) -> None:
    assert slots_by_day(agenda(client, admin_auth))[day] == expected


def test_it_says_when_the_month_was_published(client: TestClient, session: Session, admin_auth: Headers) -> None:
    assert agenda(client, admin_auth)["published_at"] is None
    session.add(PublishedMonth(year=2031, month=3))
    session.commit()
    assert agenda(client, admin_auth)["published_at"] is not None


def test_booked_clients_of_the_month(
    client: TestClient, ana: User, make_appointment: MakeAppointment, admin_auth: Headers
) -> None:
    def booked(month: int = 3) -> tuple[int, int]:
        detail = agenda(client, admin_auth, month)
        return detail["booked_clients"], detail["booked_appointments"]

    assert booked() == (1, 1)
    make_appointment(ana, datetime(2031, 3, 12, 10), status=AppointmentStatus.COMPLETED)
    make_appointment(ana, datetime(2031, 3, 19, 10), status=AppointmentStatus.CANCELLED)
    make_appointment(ana, datetime(2031, 3, 26, 10), status=AppointmentStatus.NO_SHOW)
    # The completed one counts, cancelled and no-show do not, and the same client counts once.
    assert booked() == (1, 2)
    assert booked(month=4) == (0, 0)


def test_the_studio_can_open_a_monday(client: TestClient, admin_auth: Headers) -> None:
    monday = {"day": "2031-03-17", "is_open": True}
    detail_of(client.put("/v1/admin/schedule-exceptions", json=monday, headers=admin_auth))
    assert slots_by_day(agenda(client, admin_auth))["2031-03-17"] == ALL_FREE


def test_access_and_validation(client: TestClient, admin_auth: Headers) -> None:
    assert client.get(URL, params={"year": 2031, "month": 13}, headers=admin_auth).status_code == 422
    assert client.get(URL, params=MARCH).status_code == 401
