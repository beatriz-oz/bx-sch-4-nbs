"""The studio's list of appointments (GET /admin/appointments)."""

from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from bx_sch_4_nbs.database.models import User
from bx_sch_4_nbs.database.types import AppointmentStatus, CancellationReason
from tests.helpers import Headers, MakeAppointment, detail_of

URL = "/v1/admin/appointments"
MARCH = {"start_date": "2030-03-01", "end_date": "2030-03-31"}
LONG_AGO = datetime(2020, 1, 1)


@pytest.fixture(autouse=True)
def march(ana: User, make_appointment: MakeAppointment) -> None:
    make_appointment(ana, datetime(2030, 3, 12, 14), created_at=LONG_AGO)
    make_appointment(
        ana,
        datetime(2030, 3, 13, 14),
        status=AppointmentStatus.CONFIRMED,
        deposit_paid_at=LONG_AGO,
        attendance_confirmed_at=LONG_AGO,
        created_at=LONG_AGO,
    )
    make_appointment(
        ana,
        datetime(2030, 3, 14, 14),
        status=AppointmentStatus.CANCELLED,
        deposit_paid_at=LONG_AGO,
        cancellation_reason=CancellationReason.CLIENT_EARLY,
        cancelled_at=LONG_AGO,
        created_at=LONG_AGO,
    )


@pytest.fixture
def rows(client: TestClient, admin_auth: Headers) -> dict[str, dict[str, Any]]:
    """The appointments of March, by day."""
    detail = detail_of(client.get(URL, params=MARCH, headers=admin_auth))
    return {row["scheduled_at"][:10]: row for row in detail}


def test_each_appointment_comes_with_its_client(rows: dict[str, dict[str, Any]]) -> None:
    assert set(rows) == {"2030-03-12", "2030-03-13", "2030-03-14"}
    assert rows["2030-03-12"]["client"]["instagram"] == "ana.test"


def test_times_are_sent_in_the_lisbon_time_zone(rows: dict[str, dict[str, Any]]) -> None:
    assert datetime.fromisoformat(rows["2030-03-12"]["scheduled_at"]).isoformat() == "2030-03-12T14:00:00+00:00"


def test_an_old_unpaid_deposit_is_overdue(rows: dict[str, dict[str, Any]]) -> None:
    assert rows["2030-03-12"]["deposit_overdue"] is True
    assert rows["2030-03-12"]["deposit_paid"] is False


def test_a_confirmed_appointment_is_paid_and_never_overdue(rows: dict[str, dict[str, Any]]) -> None:
    assert rows["2030-03-13"]["deposit_paid"] is True
    assert rows["2030-03-13"]["attendance_confirmed"] is True
    assert rows["2030-03-13"]["deposit_overdue"] is False


def test_an_early_cancellation_with_a_paid_deposit_is_a_refund_due(rows: dict[str, dict[str, Any]]) -> None:
    assert rows["2030-03-14"]["refund_due"] is True


def test_filter_by_status(client: TestClient, admin_auth: Headers) -> None:
    detail = detail_of(client.get(URL, params={**MARCH, "status": "Scheduled"}, headers=admin_auth))
    assert [row["scheduled_at"][:10] for row in detail] == ["2030-03-12"]


def test_end_before_start_is_refused(client: TestClient, admin_auth: Headers) -> None:
    inverted = {"start_date": "2030-03-31", "end_date": "2030-03-01"}
    assert client.get(URL, params=inverted, headers=admin_auth).status_code == 422


def test_a_client_cannot_list_them(client: TestClient, ana_auth: Headers) -> None:
    assert client.get(URL, params=MARCH, headers=ana_auth).status_code == 403
