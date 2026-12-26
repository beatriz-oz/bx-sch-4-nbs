"""The attendance confirmation link (POST /appointments/attendance/confirm)."""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from bx_sch_4_nbs.database.models import Appointment, User
from bx_sch_4_nbs.database.types import AppointmentStatus
from bx_sch_4_nbs.helpers.authentication import create_access_token, create_attendance_token
from tests.helpers import MakeAppointment, detail_of


def confirm(client: TestClient, token: str) -> Response:
    return client.post("/v1/appointments/attendance/confirm", json={"token": token})


def token_for(appointment: Appointment, expires_at: datetime) -> str:
    assert appointment.id is not None
    return create_attendance_token(appointment.id, expires_at)


@pytest.fixture
def deadline(now: datetime) -> datetime:
    return now + timedelta(hours=16)


def test_confirming_twice_keeps_the_first_date(
    client: TestClient, ana: User, now: datetime, deadline: datetime, make_appointment: MakeAppointment
) -> None:
    token = token_for(make_appointment(ana, now + timedelta(hours=20)), deadline)
    first = detail_of(confirm(client, token))["attendance_confirmed_at"]
    assert first is not None
    assert detail_of(confirm(client, token))["attendance_confirmed_at"] == first


def test_an_expired_link(client: TestClient, ana: User, now: datetime, make_appointment: MakeAppointment) -> None:
    appointment = make_appointment(ana, now + timedelta(hours=20))
    assert confirm(client, token_for(appointment, now - timedelta(minutes=1))).status_code == 400


def test_a_login_token_is_not_a_confirmation_link(client: TestClient, ana: User) -> None:
    assert confirm(client, create_access_token(ana)).status_code == 400


def test_a_cancelled_or_unknown_appointment(
    client: TestClient, ana: User, now: datetime, deadline: datetime, make_appointment: MakeAppointment
) -> None:
    cancelled = make_appointment(ana, now + timedelta(hours=20), status=AppointmentStatus.CANCELLED)
    assert confirm(client, token_for(cancelled, deadline)).status_code == 409
    assert confirm(client, create_attendance_token(999999, deadline)).status_code == 404
