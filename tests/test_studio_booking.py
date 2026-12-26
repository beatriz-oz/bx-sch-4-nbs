"""The studio books for a client (POST /admin/appointments): any day and time, any service, any price."""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlmodel import Session, select

from bx_sch_4_nbs.database.models import Appointment, Policy, User
from bx_sch_4_nbs.database.queries.prices import calculate_price
from bx_sch_4_nbs.database.queries.schedule import appointments_needing_reminder
from bx_sch_4_nbs.database.types import NailArtLevel, NailSize, Service
from bx_sch_4_nbs.helpers.common import to_studio_time
from bx_sch_4_nbs.helpers.security import required_email
from tests.helpers import Headers, MakeAppointment, MakeUser, Outbox, detail_of

URL = "/v1/admin/appointments"
BIA = {"name": "Bia", "last_name": "Encaixe", "email": "bia.new@client.com", "phone": "+351912000111"}
CONFIRMED = "Your appointment has been confirmed"
DEPOSIT_TO_PAY = "a €10 deposit is required"


def lisbon(moment: datetime) -> str:
    """The studio's page sends the time as she sees it, without a time zone."""
    return to_studio_time(moment).replace(tzinfo=None).isoformat()


@pytest.fixture
def far(now: datetime) -> datetime:
    return now + timedelta(days=12)


@pytest.fixture
def removal(ana: User, far: datetime, policy: Policy) -> dict[str, Any]:
    """A valid booking for Ana: each test changes what it needs."""
    return {"scheduled_at": lisbon(far), "service": "Removal", "estimated_price": "10", "user_id": ana.id}


def book(client: TestClient, headers: Headers, body: dict[str, Any], **changes: Any) -> Response:
    return client.post(URL, json={**body, **changes}, headers=headers)


# --- who and when ---


def test_a_new_client_on_a_monday_at_an_odd_time(
    client: TestClient, session: Session, now: datetime, policy: Policy, admin_auth: Headers, outbox: Outbox
) -> None:
    monday = to_studio_time(now + timedelta(days=10))
    monday += timedelta(days=-monday.weekday() % 7)
    monday = monday.replace(hour=11, minute=37, second=45, tzinfo=None)
    body = {
        "scheduled_at": monday.isoformat(),
        "service": "Application",
        "nail_size": "XL",
        "nail_art_level": "Level 2",
        "estimated_price": "58.00",
        "new_client": BIA,
    }
    detail = detail_of(book(client, admin_auth, body), 201)
    # The seconds are dropped.
    assert detail["scheduled_at"].startswith(f"{monday:%Y-%m-%d}T11:37:00")
    assert detail["status"] == "Scheduled"
    assert Decimal(str(detail["estimated_price"])) == Decimal(58)

    saved = session.exec(select(Appointment)).one()
    assert saved.policy_id == policy.id
    assert saved.policies_accepted_at is None
    assert saved.attendance_confirmed_at is None
    bia = session.get(User, saved.user_id)
    assert bia is not None
    assert (bia.name, bia.last_name) == ("Bia", "Encaixe")
    assert not bia.is_active
    assert bia.password_hash is None

    assert outbox.recipients == ["bia.new@client.com"]
    assert DEPOSIT_TO_PAY in outbox[0].body


def test_in_the_next_hours_the_attendance_is_already_confirmed(
    client: TestClient,
    session: Session,
    now: datetime,
    removal: dict[str, Any],
    admin_auth: Headers,
    outbox: Outbox,
) -> None:
    soon = lisbon(now + timedelta(hours=3))
    detail = detail_of(book(client, admin_auth, removal, scheduled_at=soon), 201)
    assert detail["attendance_confirmed"] is True
    assert outbox == []
    assert appointments_needing_reminder(session, now + timedelta(hours=2, minutes=30)) == []


def test_in_the_past_to_complete_the_history(
    client: TestClient, now: datetime, removal: dict[str, Any], admin_auth: Headers, outbox: Outbox
) -> None:
    before = lisbon(now - timedelta(days=2))
    detail = detail_of(book(client, admin_auth, removal, scheduled_at=before), 201)
    assert detail["attendance_confirmed"] is False
    assert outbox == []
    detail_of(client.post(f"{URL}/{detail['id']}/complete", json={"final_price": "10"}, headers=admin_auth))


# --- errors ---


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"new_client": BIA}, id="a client and a new client"),
        pytest.param({"user_id": None}, id="no client"),
        pytest.param({"service": "Other"}, id="Other without a description"),
        pytest.param({"service": "Other", "notes": "x", "nail_size": "M"}, id="Other with a size"),
        pytest.param({"service": "Application"}, id="application without a size"),
        pytest.param({"estimated_price": "-1"}, id="negative price"),
        pytest.param({"service": "Other", "notes": "x", "deposit_paid": True}, id="deposit of a service without one"),
    ],
)
def test_invalid_bookings(
    client: TestClient, removal: dict[str, Any], admin_auth: Headers, changes: dict[str, Any]
) -> None:
    assert book(client, admin_auth, removal, **changes).status_code == 422


def test_a_time_already_booked(client: TestClient, removal: dict[str, Any], admin_auth: Headers) -> None:
    detail_of(book(client, admin_auth, removal), 201)
    assert book(client, admin_auth, removal).status_code == 409


def test_a_new_client_with_a_phone_already_registered(
    client: TestClient, make_user: MakeUser, removal: dict[str, Any], admin_auth: Headers
) -> None:
    make_user("Bia", phone=BIA["phone"])
    assert book(client, admin_auth, removal, user_id=None, new_client=BIA).status_code == 409


def test_unknown_client_and_access(
    client: TestClient, admin: User, removal: dict[str, Any], admin_auth: Headers, ana_auth: Headers
) -> None:
    assert book(client, admin_auth, removal, user_id=999999).status_code == 404
    assert book(client, admin_auth, removal, user_id=admin.id).status_code == 404
    assert book(client, ana_auth, removal).status_code == 403


# --- Other: anything else, described in the notes, at the price she types ---


def test_other(client: TestClient, ana: User, removal: dict[str, Any], admin_auth: Headers, outbox: Outbox) -> None:
    repair = {"service": "Other", "estimated_price": "5", "notes": "Repair of 1 broken nail"}
    detail = detail_of(book(client, admin_auth, removal, **repair), 201)
    assert detail["notes"] == "Repair of 1 broken nail"
    assert outbox.recipients == [required_email(ana.email_encrypted)]
    # No deposit.
    assert outbox[0].body.startswith(CONFIRMED)

    # Recalculating gives the price she typed, whatever the details.
    details = {"extra_charms": 4, "nail_art_level": "Level 3"}
    estimate = detail_of(client.post(f"{URL}/{detail['id']}/estimate", json=details, headers=admin_auth))
    assert Decimal(str(estimate["price"])) == Decimal(5)


def test_clients_cannot_book_other(client: TestClient, far: datetime, policy: Policy, ana_auth: Headers) -> None:
    body = {"scheduled_at": lisbon(far), "service": "Other"}
    assert client.post("/v1/appointments/estimate", json=body, headers=ana_auth).status_code == 422
    booking = {**body, "policy_id": policy.id, "accept_policies": True}
    assert client.post("/v1/appointments", json=booking, headers=ana_auth).status_code == 422


def test_other_has_no_table_price(session: Session) -> None:
    with pytest.raises(ValueError):
        calculate_price(session, service=Service.OTHER, nail_size=None, nail_art_level=None)
    application = calculate_price(
        session, service=Service.APPLICATION, nail_size=NailSize.MEDIUM, nail_art_level=NailArtLevel.LEVEL_1
    )
    assert application > 0


@pytest.mark.parametrize(("service", "overdue"), [(Service.OTHER, False), (Service.REMOVAL, True)])
def test_only_services_with_a_deposit_can_be_overdue(
    client: TestClient,
    ana: User,
    far: datetime,
    make_appointment: MakeAppointment,
    admin_auth: Headers,
    service: Service,
    overdue: bool,
) -> None:
    make_appointment(ana, far, service=service, created_at=datetime(2020, 1, 1), notes="old one")
    day = to_studio_time(far).date().isoformat()
    [row] = detail_of(client.get(URL, params={"start_date": day, "end_date": day}, headers=admin_auth))
    assert row["deposit_overdue"] is overdue


# --- the deposit ---


def pending_deposits(client: TestClient, headers: Headers) -> list[int]:
    detail = detail_of(client.get("/v1/admin/payments", headers=headers))
    return [row["id"] for row in detail["pending_deposits"]]


def test_with_the_deposit_already_paid(
    client: TestClient, removal: dict[str, Any], admin_auth: Headers, outbox: Outbox
) -> None:
    detail = detail_of(book(client, admin_auth, removal, deposit_paid=True), 201)
    assert detail["status"] == "Confirmed"
    assert detail["deposit_paid"] is True
    assert outbox[-1].body.startswith(CONFIRMED)
    assert pending_deposits(client, admin_auth) == []


def test_with_the_deposit_to_pay(
    client: TestClient, removal: dict[str, Any], admin_auth: Headers, outbox: Outbox
) -> None:
    detail = detail_of(book(client, admin_auth, removal), 201)
    assert detail["status"] == "Scheduled"
    assert detail["deposit_paid"] is False
    assert DEPOSIT_TO_PAY in outbox[-1].body
    assert pending_deposits(client, admin_auth) == [detail["id"]]
