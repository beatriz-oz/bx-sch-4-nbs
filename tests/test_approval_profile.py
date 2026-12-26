"""Clients create a password only after the studio approves them; and the client profile the studio sees."""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from bx_sch_4_nbs.database.models import Appointment, User
from bx_sch_4_nbs.database.types import AppointmentStatus, CancellationReason, Service
from tests.helpers import Headers, MakeAppointment, MakeUser, Outbox, auth, detail_of

PHONE = "+351913111111"


@pytest.fixture
def newcomer(make_user: MakeUser) -> User:
    """A client after her first check-in: no password, not approved."""
    return make_user("Nora", phone=PHONE, is_active=False, approved_at=None)


@pytest.fixture
def first_visit(newcomer: User, now: datetime, make_appointment: MakeAppointment) -> Appointment:
    return make_appointment(
        newcomer, now - timedelta(hours=3), status=AppointmentStatus.CONFIRMED, service=Service.APPLICATION
    )


def start_activation(client: TestClient) -> Response:
    return client.post("/v1/auth/activation/start", json={"phone": PHONE})


def set_approval(client: TestClient, user: User, approved: bool, headers: Headers) -> Response:
    return client.put(f"/v1/admin/clients/{user.id}/approval", json={"approved": approved}, headers=headers)


def can_create_password(client: TestClient, user: User) -> bool:
    return detail_of(client.get("/v1/auth/me", headers=auth(user)))["can_create_password"]


def test_without_approval_she_cannot_create_a_password(client: TestClient, newcomer: User) -> None:
    assert start_activation(client).status_code == 403
    assert can_create_password(client, newcomer) is False


def test_a_client_with_a_password_does_not_need_another(client: TestClient, ana: User) -> None:
    assert can_create_password(client, ana) is False


def test_completing_her_appointment_can_approve_her(
    client: TestClient, newcomer: User, first_visit: Appointment, admin_auth: Headers
) -> None:
    body = {"final_price": "45", "duration_minutes": 165, "notes": "Loved the chrome", "approve_client": True}
    url = f"/v1/admin/appointments/{first_visit.id}/complete"
    assert detail_of(client.post(url, json=body, headers=admin_auth))["client"]["approved"] is True
    assert can_create_password(client, newcomer) is True
    assert start_activation(client).status_code == 200


def test_revoking_the_approval_also_cancels_the_code_already_sent(
    client: TestClient, newcomer: User, admin_auth: Headers, outbox: Outbox
) -> None:
    assert detail_of(set_approval(client, newcomer, True, admin_auth))["client"]["approved"] is True
    assert start_activation(client).status_code == 200
    code = outbox[-1].code

    assert detail_of(set_approval(client, newcomer, False, admin_auth))["client"]["approved"] is False
    assert start_activation(client).status_code == 403
    body = {"phone": PHONE, "code": code, "password": "new-password-1"}
    assert client.post("/v1/auth/activation/confirm", json=body).status_code == 400

    assert detail_of(set_approval(client, newcomer, True, admin_auth))["client"]["approved"] is True


def test_the_profile(
    client: TestClient, newcomer: User, now: datetime, make_appointment: MakeAppointment, admin_auth: Headers
) -> None:
    def visit(days: int, status: AppointmentStatus, price: int | None = None, notes: str | None = None) -> Appointment:
        reason = CancellationReason.CLIENT_EARLY if status == AppointmentStatus.CANCELLED else None
        return make_appointment(
            newcomer,
            now + timedelta(days=days),
            status=status,
            final_price=price,
            completion_notes=notes,
            cancellation_reason=reason,
        )

    visit(-40, AppointmentStatus.COMPLETED, 55)
    visit(-20, AppointmentStatus.NO_SHOW)
    visit(-10, AppointmentStatus.CANCELLED)
    visit(-1, AppointmentStatus.COMPLETED, 45, "Loved the chrome")
    upcoming = visit(7, AppointmentStatus.SCHEDULED)

    detail = detail_of(client.get(f"/v1/admin/clients/{newcomer.id}", headers=admin_auth))
    assert detail["client"]["phone"] == PHONE
    assert detail["client"]["visits"] == 2
    assert detail["client"]["next_appointment"] is not None
    assert Decimal(str(detail["total_spent"])) == Decimal(100)
    assert detail["no_shows"] == 1
    assert detail["cancellations"] == 1
    # Every appointment, the most recent first, with the notes from completing it.
    assert len(detail["appointments"]) == 5
    assert detail["appointments"][0]["id"] == upcoming.id
    assert detail["appointments"][1]["completion_notes"] == "Loved the chrome"


def test_profile_access(client: TestClient, admin: User, ana: User, admin_auth: Headers, ana_auth: Headers) -> None:
    assert client.get(f"/v1/admin/clients/{admin.id}", headers=admin_auth).status_code == 404
    assert client.get("/v1/admin/clients/999999", headers=admin_auth).status_code == 404
    assert client.get(f"/v1/admin/clients/{ana.id}", headers=ana_auth).status_code == 403
    assert set_approval(client, ana, True, ana_auth).status_code == 403
