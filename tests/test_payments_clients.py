"""The studio's payments page (deposits, refunds, cancellations) and her list of clients."""

from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from bx_sch_4_nbs.database.models import Appointment, User
from bx_sch_4_nbs.database.types import AppointmentStatus, CancellationReason, Service
from tests.helpers import Headers, MakeAppointment, MakeUser, detail_of


def payments(client: TestClient, headers: Headers) -> dict[str, list[int]]:
    """The ids of each list of the payments page."""
    detail = detail_of(client.get("/v1/admin/payments", headers=headers))
    return {name: [row["id"] for row in rows] for name, rows in detail.items()}


def refund(client: TestClient, appointment_id: int | None, headers: Headers) -> Response:
    return client.post(f"/v1/admin/appointments/{appointment_id}/refund", headers=headers)


@pytest.fixture
def paid_at(now: datetime) -> datetime:
    return now - timedelta(days=60)


@pytest.fixture
def confirmed(ana: User, now: datetime, paid_at: datetime, make_appointment: MakeAppointment) -> Appointment:
    return make_appointment(ana, now + timedelta(days=12), status=AppointmentStatus.CONFIRMED, deposit_paid_at=paid_at)


@pytest.fixture
def cancelled(
    ana: User, now: datetime, paid_at: datetime, make_appointment: MakeAppointment
) -> dict[CancellationReason, Appointment]:
    """One paid and cancelled appointment for each reason; the studio's was 40 days ago, the others this week."""
    days_ago = {
        CancellationReason.CLIENT_EARLY: 5,
        CancellationReason.CLIENT_LATE: 1,
        CancellationReason.BY_STUDIO: 40,
    }
    return {
        reason: make_appointment(
            ana,
            now + timedelta(days=20 - days),
            status=AppointmentStatus.CANCELLED,
            deposit_paid_at=paid_at,
            cancellation_reason=reason,
            cancelled_at=now - timedelta(days=days),
        )
        for reason, days in days_ago.items()
    }


# --- payments ---


@pytest.mark.usefixtures("confirmed")
def test_pending_deposits(
    client: TestClient, ana: User, now: datetime, make_appointment: MakeAppointment, admin_auth: Headers
) -> None:
    waiting = make_appointment(ana, now + timedelta(days=10))
    make_appointment(ana, now + timedelta(days=11), service=Service.OTHER, notes="repair")
    make_appointment(ana, now - timedelta(days=3))
    # Not the confirmed one, the one without a deposit (Other), nor the past one.
    assert payments(client, admin_auth)["pending_deposits"] == [waiting.id]


def test_refunds_due_and_recent_cancellations(
    client: TestClient, cancelled: dict[CancellationReason, Appointment], admin_auth: Headers
) -> None:
    early = cancelled[CancellationReason.CLIENT_EARLY].id
    late = cancelled[CancellationReason.CLIENT_LATE].id
    by_studio = cancelled[CancellationReason.BY_STUDIO].id
    lists = payments(client, admin_auth)
    assert lists["refunds_due"] == [by_studio, early]
    # The last 30 days, the most recent first.
    assert lists["recent_cancellations"] == [late, early]


def test_marking_a_refund_as_done(
    client: TestClient, cancelled: dict[CancellationReason, Appointment], admin_auth: Headers
) -> None:
    early = cancelled[CancellationReason.CLIENT_EARLY].id
    detail = detail_of(refund(client, early, admin_auth))
    assert detail["deposit_refunded_at"] is not None
    assert detail["refund_due"] is False
    assert early not in payments(client, admin_auth)["refunds_due"]
    # Again: the date stays the same.
    assert detail_of(refund(client, early, admin_auth))["deposit_refunded_at"] == detail["deposit_refunded_at"]


def test_refunds_that_are_not_due(
    client: TestClient,
    confirmed: Appointment,
    cancelled: dict[CancellationReason, Appointment],
    admin_auth: Headers,
    ana_auth: Headers,
) -> None:
    assert refund(client, cancelled[CancellationReason.CLIENT_LATE].id, admin_auth).status_code == 409
    assert refund(client, confirmed.id, admin_auth).status_code == 409
    assert refund(client, 999999, admin_auth).status_code == 404
    assert refund(client, cancelled[CancellationReason.BY_STUDIO].id, ana_auth).status_code == 403
    assert client.get("/v1/admin/payments", headers=ana_auth).status_code == 403


# --- the list of clients ---


def overview(client: TestClient, headers: Headers, group: str) -> dict[str, dict[str, Any]]:
    """The clients of a group, by name."""
    response = client.get("/v1/admin/clients/overview", params={"group": group}, headers=headers)
    return {row["name"]: row for row in detail_of(response)}


def test_registered_clients(
    client: TestClient, make_user: MakeUser, now: datetime, make_appointment: MakeAppointment, admin_auth: Headers
) -> None:
    regular = make_user("Regular", email="regular@zz.com", phone="+351912000000")
    make_user("Quiet")
    make_user("Pending", is_active=False)
    for days in (-40, -10):
        make_appointment(regular, now + timedelta(days=days), status=AppointmentStatus.COMPLETED)
    make_appointment(regular, now - timedelta(days=3))
    for days in (10, 11):
        make_appointment(regular, now + timedelta(days=days))

    clients = overview(client, admin_auth, "registered")
    assert set(clients) == {"Regular", "Quiet"}

    row = clients["Regular"]
    assert (row["email"], row["phone"]) == ("regular@zz.com", "+351912000000")
    # Only the completed ones are visits; the next one is the nearest.
    assert row["visits"] == 2
    assert row["last_visit"][:10] == str((now - timedelta(days=10)).date())
    assert row["next_appointment"][:10] == str((now + timedelta(days=10)).date())

    quiet = clients["Quiet"]
    assert (quiet["visits"], quiet["last_visit"], quiet["next_appointment"]) == (0, None, None)


def test_pending_clients_have_no_password(
    client: TestClient,
    ana: User,
    make_user: MakeUser,
    now: datetime,
    make_appointment: MakeAppointment,
    admin_auth: Headers,
) -> None:
    pending = make_user("Pending", is_active=False)
    make_appointment(pending, now + timedelta(days=20), status=AppointmentStatus.CANCELLED)
    clients = overview(client, admin_auth, "pending")
    assert set(clients) == {"Pending"}
    assert clients["Pending"]["next_appointment"] is None


def test_clients_access_and_validation(client: TestClient, admin_auth: Headers, ana_auth: Headers) -> None:
    url = "/v1/admin/clients/overview"
    assert client.get(url, params={"group": "x"}, headers=admin_auth).status_code == 422
    assert client.get(url, headers=ana_auth).status_code == 403
