"""
Removal requests: the client asks on the site (no day or time) and talks to the studio on Instagram;
the studio sees the request, and booking the removal closes it.
"""

from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlmodel import Session

from bx_sch_4_nbs.config import settings
from bx_sch_4_nbs.database.models import Policy, RemovalRequest, User
from bx_sch_4_nbs.database.types import RemovalRequestStatus
from tests.helpers import Headers, MakeUser, Outbox, api_time, auth, detail_of

URL = "/v1/removal-requests"
ADMIN_URL = "/v1/admin/removal-requests"
APPLICATION = {"service": "Application", "nail_size": "M", "nail_art_level": "Level 1"}


@pytest.fixture
def bia(make_user: MakeUser) -> User:
    return make_user("Bia")


@pytest.fixture
def request_id(client: TestClient, ana_auth: Headers, outbox: Outbox) -> int:
    """Ana's request, still open."""
    request = detail_of(client.post(URL, headers=ana_auth, json={}), 201)
    outbox.clear()
    return request["id"]


def pending_ids(client: TestClient, headers: Headers) -> list[int]:
    return [item["id"] for item in detail_of(client.get(ADMIN_URL, headers=headers))]


def book(client: TestClient, headers: Headers, user: User, when: datetime, **changes: Any) -> dict[str, Any]:
    """The studio books for the client."""
    body = {"scheduled_at": api_time(when), "service": "Removal", "estimated_price": "10", "user_id": user.id}
    return detail_of(client.post("/v1/admin/appointments", headers=headers, json={**body, **changes}), 201)


def dismiss(client: TestClient, headers: Headers, request_id: int) -> Response:
    return client.post(f"{ADMIN_URL}/{request_id}/dismiss", headers=headers)


# --- the client asks ---


def test_asking_tells_the_studio(client: TestClient, ana_auth: Headers, outbox: Outbox) -> None:
    assert detail_of(client.get(f"{URL}/pending", headers=ana_auth)) is None
    notes = "  Tenho gel, prefiro de manha  "
    request = detail_of(client.post(URL, headers=ana_auth, json={"notes": notes}), 201)
    assert request["status"] == "Pending"
    assert request["notes"] == "Tenho gel, prefiro de manha"
    assert detail_of(client.get(f"{URL}/pending", headers=ana_auth))["id"] == request["id"]

    [message] = outbox
    assert message.to == settings.studio_notification_email
    assert "@ana.test" in message.body
    assert "Tenho gel" in message.body
    assert "/admin/removals" in message.body


@pytest.mark.usefixtures("request_id")
def test_one_open_request_at_a_time(client: TestClient, ana_auth: Headers, outbox: Outbox) -> None:
    assert "@nailsbyscooby" in detail_of(client.post(URL, headers=ana_auth, json={}), 409)
    assert outbox == []


@pytest.mark.usefixtures("request_id")
def test_she_sees_only_her_own_request(client: TestClient, bia: User) -> None:
    assert detail_of(client.get(f"{URL}/pending", headers=auth(bia))) is None


def test_the_note(client: TestClient, ana_auth: Headers) -> None:
    assert client.post(URL, headers=ana_auth, json={"notes": "x" * 1001}).status_code == 422
    assert detail_of(client.post(URL, headers=ana_auth, json={"notes": "   "}), 201)["notes"] is None


def test_access(client: TestClient, ana_auth: Headers, request_id: int) -> None:
    assert client.post(URL, json={}).status_code == 401
    assert client.get(ADMIN_URL, headers=ana_auth).status_code == 403
    assert dismiss(client, ana_auth, request_id).status_code == 403


def test_she_cannot_choose_the_time_herself(
    client: TestClient, now: datetime, policy: Policy, ana_auth: Headers
) -> None:
    body = {
        "scheduled_at": api_time(now + timedelta(days=20)),
        "service": "Removal",
        "policy_id": policy.id,
        "accept_policies": True,
    }
    response = client.post("/v1/appointments", headers=ana_auth, json=body)
    assert response.status_code == 422
    assert "@nailsbyscooby" in response.text
    # The simulator still gives the price.
    assert client.get("/v1/prices/simulate", params={"service": "Removal"}).status_code == 200


# --- the studio's list ---


def test_the_list_has_the_oldest_first_and_the_contacts(
    client: TestClient, ana: User, bia: User, request_id: int, admin_auth: Headers
) -> None:
    second = detail_of(client.post(URL, headers=auth(bia), json={}), 201)
    listed = detail_of(client.get(ADMIN_URL, headers=admin_auth))
    assert [item["id"] for item in listed] == [request_id, second["id"]]
    assert listed[0]["client"]["instagram"] == ana.instagram
    assert listed[0]["client"]["phone"].startswith("+351")


@pytest.mark.usefixtures("policy")
def test_booking_the_removal_closes_only_her_request(
    client: TestClient, session: Session, ana: User, bia: User, now: datetime, request_id: int, admin_auth: Headers
) -> None:
    other = detail_of(client.post(URL, headers=auth(bia), json={}), 201)
    removal = book(client, admin_auth, ana, now + timedelta(days=10))
    assert pending_ids(client, admin_auth) == [other["id"]]

    request = session.get(RemovalRequest, request_id)
    assert request is not None
    assert request.status == RemovalRequestStatus.SCHEDULED
    assert request.appointment_id == removal["id"]
    assert request.closed_at is not None
    assert dismiss(client, admin_auth, request_id).status_code == 409


@pytest.mark.parametrize(
    ("days", "changes"),
    [pytest.param(9, APPLICATION, id="another service"), pytest.param(-3, {}, id="a removal in the past")],
)
@pytest.mark.usefixtures("policy")
def test_other_bookings_leave_the_request_open(
    client: TestClient,
    ana: User,
    now: datetime,
    request_id: int,
    admin_auth: Headers,
    days: int,
    changes: dict[str, str],
) -> None:
    book(client, admin_auth, ana, now + timedelta(days=days), **changes)
    assert pending_ids(client, admin_auth) == [request_id]


def test_dismissing(client: TestClient, request_id: int, admin_auth: Headers) -> None:
    assert dismiss(client, admin_auth, request_id).status_code == 200
    assert pending_ids(client, admin_auth) == []
    assert dismiss(client, admin_auth, 999999).status_code == 404


# --- the client and her booked removal ---


@pytest.mark.usefixtures("policy", "request_id")
def test_she_can_cancel_the_removal_but_not_change_it(
    client: TestClient, ana: User, now: datetime, admin_auth: Headers, ana_auth: Headers
) -> None:
    removal = book(client, admin_auth, ana, now + timedelta(days=10))
    [listed] = detail_of(client.get("/v1/appointments", headers=ana_auth))
    assert listed["can_change"] is False

    url = f"/v1/appointments/{removal['id']}"
    body = {"scheduled_at": api_time(now + timedelta(days=20)), **APPLICATION}
    assert "@nailsbyscooby" in detail_of(client.put(url, headers=ana_auth, json=body), 409)
    detail_of(client.post(f"{url}/cancel", headers=ana_auth, json={}))
    # And then ask again.
    assert client.post(URL, headers=ana_auth, json={}).status_code == 201
