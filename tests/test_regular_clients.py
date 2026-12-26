"""
Regular clients the studio adds herself: with all their details (they only create a password) or only
with the Instagram (they give the rest at their check-in). Both are approved from the start.
"""

from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlmodel import Session, select

from bx_sch_4_nbs.database.models import PreApprovedInstagram, User
from bx_sch_4_nbs.scripts.process_appointments import process_reminders
from tests.helpers import Headers, MakeAppointment, Outbox, api_time, bearer, detail_of

LIST_URL = "/v1/admin/pre-approved-instagrams"
LIA_EMAIL, LIA_PHONE = "lia@regular-test.pt", "+351917444001"
MIA_EMAIL, MIA_PHONE = "mia@regular-test.pt", "+351917444009"


def pre_approve(api: TestClient, headers: Headers, **body: Any) -> Response:
    return api.post(LIST_URL, json=body, headers=headers)


def pending_clients(client: TestClient, headers: Headers) -> dict[int, dict[str, Any]]:
    response = client.get("/v1/admin/clients/overview", params={"group": "pending"}, headers=headers)
    return {row["id"]: row for row in detail_of(response)}


def check_in(client: TestClient, instagram: str, email: str = MIA_EMAIL, phone: str = MIA_PHONE) -> Response:
    body = {"instagram": instagram, "name": "Mia", "last_name": "Costa", "email": email, "phone": phone}
    return client.post("/v1/auth/checkin/start", json=body)


def verify(client: TestClient, instagram: str, code: str) -> Response:
    return client.post("/v1/auth/checkin/verify", json={"instagram": instagram, "code": code})


def create_password(client: TestClient, headers: Headers, password: str = "mia-password-1") -> Response:
    return client.post("/v1/auth/me/activate", headers=headers, json={"password": password})


# --- added with all her details ---


@pytest.fixture
def lia(client: TestClient, session: Session, admin_auth: Headers) -> User:
    details = {"name": "Lia", "last_name": "Regular", "email": LIA_EMAIL, "phone": LIA_PHONE}
    detail = detail_of(pre_approve(client, admin_auth, instagram="@Lia.Regular", client=details), 201)
    assert detail["instagram"] == "lia.regular"
    user = session.get(User, detail["client_id"])
    assert user is not None
    return user


def test_a_handle_alone_creates_no_account(client: TestClient, session: Session, admin_auth: Headers) -> None:
    detail = detail_of(pre_approve(client, admin_auth, instagram="just.handle"), 201)
    assert detail["client_id"] is None
    assert session.exec(select(User).where(User.instagram == "just.handle")).first() is None


def test_her_account_is_approved_without_a_password(client: TestClient, admin_auth: Headers, lia: User) -> None:
    assert lia.id is not None
    assert lia.approved_at is not None
    assert lia.password_hash is None
    assert not lia.is_active
    assert not lia.email_verified
    assert pending_clients(client, admin_auth)[lia.id]["approved"] is True
    # The studio finds her to book.
    found = detail_of(client.get("/v1/admin/clients", params={"search": "Lia"}, headers=admin_auth))
    assert [row["id"] for row in found] == [lia.id]


def test_she_only_creates_her_password(client: TestClient, session: Session, lia: User, outbox: Outbox) -> None:
    assert client.post("/v1/auth/activation/start", json={"phone": LIA_PHONE}).status_code == 200
    assert outbox.recipients == [LIA_EMAIL]
    body = {"phone": LIA_PHONE, "code": outbox[0].code, "password": "lia-password-1"}
    assert "access_token" in detail_of(client.post("/v1/auth/activation/confirm", json=body))
    session.refresh(lia)
    assert lia.is_active
    assert lia.email_verified


@pytest.mark.parametrize(
    ("contacts", "status_code"),
    [
        pytest.param({"email": "x@regular-test.pt", "phone": LIA_PHONE}, 409, id="phone already registered"),
        pytest.param({"email": "nope", "phone": "+351917444002"}, 422, id="invalid email"),
    ],
)
@pytest.mark.usefixtures("lia")
def test_a_problem_with_her_details_adds_nothing(
    client: TestClient, admin_auth: Headers, contacts: dict[str, str], status_code: int
) -> None:
    details = {"name": "X", "last_name": "Y", **contacts}
    assert pre_approve(client, admin_auth, instagram="other.regular", client=details).status_code == status_code
    listed = detail_of(client.get(LIST_URL, headers=admin_auth))
    assert [entry["instagram"] for entry in listed] == ["lia.regular"]


# --- added only with her Instagram ---


@pytest.fixture
def mia(client: TestClient, session: Session, admin_auth: Headers) -> User:
    detail = detail_of(pre_approve(client, admin_auth, instagram="mia.only", client={"name": "Mia"}), 201)
    user = session.get(User, detail["client_id"])
    assert user is not None
    return user


def test_an_account_without_email_or_phone(client: TestClient, admin_auth: Headers, mia: User) -> None:
    assert mia.id is not None
    assert mia.email_encrypted is None
    assert mia.phone_encrypted is None
    assert mia.approved_at is not None
    row = pending_clients(client, admin_auth)[mia.id]
    assert (row["email"], row["phone"]) == (None, None)
    found = detail_of(client.get("/v1/admin/clients", params={"search": "mia.only"}, headers=admin_auth))
    assert [client_row["id"] for client_row in found] == [mia.id]
    # Two accounts without email and phone do not clash.
    assert pre_approve(client, admin_auth, instagram="noa.only", client={"name": "Noa"}).status_code == 201


@pytest.mark.usefixtures("policy")
def test_booking_for_her_sends_no_email(
    client: TestClient, admin_auth: Headers, mia: User, now: datetime, outbox: Outbox
) -> None:
    body = {
        "scheduled_at": api_time(now + timedelta(days=45)),
        "service": "Removal",
        "estimated_price": "15",
        "user_id": mia.id,
    }
    detail_of(client.post("/v1/admin/appointments", json=body, headers=admin_auth), 201)
    assert outbox == []


def test_her_reminder_waits_until_she_has_an_email(
    session: Session, mia: User, now: datetime, make_appointment: MakeAppointment, outbox: Outbox
) -> None:
    soon = make_appointment(mia, now + timedelta(hours=20))
    assert process_reminders(session, now) == 0
    assert soon.reminder_sent_at is None
    assert outbox == []


def test_her_check_in_completes_the_same_account(
    client: TestClient, mia: User, now: datetime, make_appointment: MakeAppointment, outbox: Outbox
) -> None:
    mia_id = mia.id
    booked = make_appointment(mia, now + timedelta(days=45))
    assert check_in(client, "mia.only").status_code == 200
    assert outbox.recipients == [MIA_EMAIL]
    headers = bearer(verify(client, "mia.only", outbox[0].code))

    assert [row["id"] for row in detail_of(client.get("/v1/appointments", headers=headers))] == [booked.id]
    me = detail_of(client.get("/v1/auth/me", headers=headers))
    assert (me["id"], me["email"], me["last_name"]) == (mia_id, MIA_EMAIL, "Costa")
    assert me["can_create_password"] is True


@pytest.fixture
def checked_in(client: TestClient, mia: User, outbox: Outbox) -> Headers:
    """Mia confirmed her code, but has no password yet."""
    assert mia.instagram is not None
    assert check_in(client, mia.instagram).status_code == 200
    headers = bearer(verify(client, mia.instagram, outbox[0].code))
    outbox.clear()
    return headers


def test_she_creates_her_password_right_after_the_check_in(client: TestClient, checked_in: Headers) -> None:
    assert create_password(client, checked_in, "short").status_code == 422
    headers = bearer(create_password(client, checked_in))
    assert detail_of(client.get("/v1/auth/me", headers=headers))["is_active"] is True
    assert create_password(client, headers, "mia-password-2").status_code == 409
    login = client.post("/v1/auth/login", json={"phone": MIA_PHONE, "password": "mia-password-1"})
    assert login.status_code == 200


# --- she closed the window before creating the password ---


@pytest.mark.usefixtures("checked_in")
def test_the_first_form_does_not_overwrite_her_details(client: TestClient) -> None:
    again = check_in(client, "mia.only", "other@regular-test.pt", "+351917444012")
    assert again.status_code == 409


@pytest.mark.usefixtures("checked_in")
def test_she_can_continue_later(client: TestClient, session: Session, mia: User, outbox: Outbox) -> None:
    detail = detail_of(client.post("/v1/auth/checkin/resume", json={"instagram": "@Mia.Only"}))
    assert detail["sent_to"] == "m***@regular-test.pt"
    assert outbox.recipients == [MIA_EMAIL]

    headers = bearer(verify(client, "mia.only", outbox[0].code))
    assert detail_of(client.get("/v1/auth/me", headers=headers))["can_create_password"] is True
    assert create_password(client, headers).status_code == 200
    # Once she has a password there is nothing to continue.
    assert client.post("/v1/auth/checkin/resume", json={"instagram": "mia.only"}).status_code == 409


def test_a_client_not_approved_cannot_create_a_password(client: TestClient, session: Session, outbox: Outbox) -> None:
    session.add(PreApprovedInstagram(instagram="new.client"))
    session.commit()
    check_in(client, "new.client")
    headers = bearer(verify(client, "new.client", outbox[0].code))
    assert create_password(client, headers).status_code == 403

    # And the answer to "continue" does not say whether a handle exists.
    not_approved = client.post("/v1/auth/checkin/resume", json={"instagram": "new.client"})
    unknown = client.post("/v1/auth/checkin/resume", json={"instagram": "nobody.at.all"})
    assert (not_approved.status_code, unknown.status_code) == (409, 409)
    assert not_approved.json() == unknown.json()


@pytest.mark.usefixtures("mia")
def test_nothing_to_continue_before_the_first_check_in(client: TestClient) -> None:
    assert client.post("/v1/auth/checkin/resume", json={"instagram": "mia.only"}).status_code == 409
