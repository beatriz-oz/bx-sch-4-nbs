"""
The studio allows a late cancellation with the deposit back (the client had told her):
the client then cancels on the site less than 48h before without losing the deposit.
"""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlmodel import Session

from bx_sch_4_nbs.database.models import Appointment, User
from bx_sch_4_nbs.database.queries import admin as admin_queries
from bx_sch_4_nbs.database.queries import changes
from bx_sch_4_nbs.database.queries.reports import keeps_deposit
from bx_sch_4_nbs.database.types import AppointmentStatus, CancellationReason
from tests.helpers import Headers, MakeAppointment, detail_of


@pytest.fixture
def tomorrow(ana: User, now: datetime, make_appointment: MakeAppointment) -> Appointment:
    """Ana's paid appointment, in 10 hours."""
    return make_appointment(
        ana,
        now + timedelta(hours=10),
        status=AppointmentStatus.CONFIRMED,
        deposit_paid_at=now - timedelta(days=3),
    )


def allow(client: TestClient, appointment_id: int | None, allowed: bool, headers: Headers) -> Response:
    url = f"/v1/admin/appointments/{appointment_id}/late-cancellation-refund"
    return client.put(url, json={"allowed": allowed}, headers=headers)


def cancel(client: TestClient, appointment: Appointment, headers: Headers) -> Response:
    """She cancels without accepting to lose the deposit."""
    url = f"/v1/appointments/{appointment.id}/cancel"
    return client.post(url, json={"accept_deposit_loss": False}, headers=headers)


def test_without_the_permission_she_must_accept_losing_the_deposit(
    client: TestClient, tomorrow: Appointment, ana_auth: Headers
) -> None:
    assert cancel(client, tomorrow, ana_auth).status_code == 409


def test_with_the_permission_the_deposit_goes_back(
    client: TestClient, session: Session, tomorrow: Appointment, admin_auth: Headers, ana_auth: Headers
) -> None:
    assert detail_of(allow(client, tomorrow.id, True, admin_auth))["late_cancellation_refund"] is True
    [listed] = detail_of(client.get("/v1/appointments", headers=ana_auth))
    assert listed["late_cancellation_refund"] is True

    assert detail_of(cancel(client, tomorrow, ana_auth))["deposit_refund_due"] is True
    # The history still says it was late, but the studio does not keep the deposit.
    assert tomorrow.cancellation_reason == CancellationReason.CLIENT_LATE
    assert not keeps_deposit(tomorrow)
    assert [appointment.id for appointment, _ in admin_queries.refunds_due(session)] == [tomorrow.id]

    refund = client.post(f"/v1/admin/appointments/{tomorrow.id}/refund", headers=admin_auth)
    assert detail_of(refund)["refund_due"] is False
    assert allow(client, tomorrow.id, False, admin_auth).status_code == 409


def test_the_permission_can_be_taken_back(
    client: TestClient, tomorrow: Appointment, admin_auth: Headers, ana_auth: Headers
) -> None:
    detail_of(allow(client, tomorrow.id, True, admin_auth))
    assert detail_of(allow(client, tomorrow.id, False, admin_auth))["late_cancellation_refund"] is False
    assert cancel(client, tomorrow, ana_auth).status_code == 409


def test_the_permission_stays_when_the_date_changes(
    client: TestClient, session: Session, tomorrow: Appointment, now: datetime, admin_auth: Headers
) -> None:
    detail_of(allow(client, tomorrow.id, True, admin_auth))
    changes.move_appointment(session, tomorrow, now + timedelta(days=700), attendance_confirmed_at=None)
    session.commit()
    assert tomorrow.late_cancellation_refund is True


def test_without_a_paid_deposit_there_is_nothing_to_give_back(
    client: TestClient,
    ana: User,
    now: datetime,
    make_appointment: MakeAppointment,
    admin_auth: Headers,
    ana_auth: Headers,
) -> None:
    unpaid = make_appointment(ana, now + timedelta(hours=10))
    detail_of(allow(client, unpaid.id, True, admin_auth))
    assert detail_of(cancel(client, unpaid, ana_auth))["deposit_refund_due"] is False


def test_only_the_studio_allows_it(
    client: TestClient, tomorrow: Appointment, admin_auth: Headers, ana_auth: Headers
) -> None:
    assert allow(client, tomorrow.id, True, ana_auth).status_code == 403
    assert allow(client, 999999, True, admin_auth).status_code == 404
