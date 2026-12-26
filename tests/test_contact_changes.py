"""Changing the email (with a code sent to the new one) and the phone, both with the password."""

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from bx_sch_4_nbs.database.models import User
from bx_sch_4_nbs.database.types import UserRole
from tests.helpers import Headers, MakeUser, Outbox, auth, detail_of

PASSWORD = "eva-password-1"
EMAIL, NEW_EMAIL = "eva@contact-test.pt", "eva.new@contact-test.pt"
PHONE, NEW_PHONE = "+351916333001", "+351916333003"
TAKEN_EMAIL, TAKEN_PHONE = "rita@contact-test.pt", "+351916333002"


@pytest.fixture
def eva_auth(make_user: MakeUser) -> Headers:
    return auth(make_user("Eva", email=EMAIL, phone=PHONE, password=PASSWORD))


@pytest.fixture
def rita(make_user: MakeUser) -> User:
    return make_user("Rita", email=TAKEN_EMAIL, phone=TAKEN_PHONE)


def ask_email(client: TestClient, headers: Headers | None, new_email: str, password: str = PASSWORD) -> Response:
    body = {"current_password": password, "new_email": new_email}
    return client.post("/v1/auth/me/email", headers=headers, json=body)


def confirm_email(client: TestClient, headers: Headers, code: str) -> Response:
    return client.post("/v1/auth/me/email/confirm", headers=headers, json={"code": code})


def change_phone(client: TestClient, headers: Headers, new_phone: str, password: str = PASSWORD) -> Response:
    body = {"current_password": password, "new_phone": new_phone}
    return client.post("/v1/auth/me/phone", headers=headers, json=body)


# --- email, step 1: the password and the new email ---


@pytest.mark.parametrize(
    ("new_email", "password", "status_code"),
    [
        # 400 and not 401: she stays logged in.
        pytest.param(NEW_EMAIL, "wrong", 400, id="wrong password"),
        pytest.param("not-an-email", PASSWORD, 422, id="invalid email"),
        pytest.param(" EVA@contact-test.pt ", PASSWORD, 400, id="her own, written another way"),
        pytest.param(TAKEN_EMAIL, PASSWORD, 409, id="of another client"),
    ],
)
@pytest.mark.usefixtures("rita")
def test_refused_new_emails(
    client: TestClient, eva_auth: Headers, outbox: Outbox, new_email: str, password: str, status_code: int
) -> None:
    assert ask_email(client, eva_auth, new_email, password).status_code == status_code
    assert outbox == []


def test_email_change_needs_a_login_and_a_password(client: TestClient, make_user: MakeUser, outbox: Outbox) -> None:
    without_password = auth(make_user("Nora", is_active=False))
    assert ask_email(client, None, NEW_EMAIL).status_code == 401
    assert ask_email(client, without_password, "nora.new@contact-test.pt").status_code == 409
    assert outbox == []


def test_the_code_goes_to_the_new_email_and_nothing_changes_yet(
    client: TestClient, eva_auth: Headers, outbox: Outbox
) -> None:
    assert detail_of(ask_email(client, eva_auth, NEW_EMAIL))["sent_to"] == "e***@contact-test.pt"
    assert outbox.recipients == [NEW_EMAIL]
    assert detail_of(client.get("/v1/auth/me", headers=eva_auth))["email"] == EMAIL
    assert ask_email(client, eva_auth, NEW_EMAIL).status_code == 429


# --- email, step 2: the code ---


def test_the_right_code_changes_the_email(client: TestClient, eva_auth: Headers, outbox: Outbox) -> None:
    detail_of(ask_email(client, eva_auth, NEW_EMAIL))
    code = outbox[0].code
    detail = detail_of(confirm_email(client, eva_auth, code))
    assert detail["email"] == NEW_EMAIL
    assert detail["email_verified"] is True

    notice = outbox[-1]
    assert notice.to == EMAIL
    assert "e***@contact-test.pt" in notice.body
    assert confirm_email(client, eva_auth, code).status_code == 400

    # The password reset now goes to the new email.
    outbox.clear()
    assert client.post("/v1/auth/password/forgot", json={"phone": PHONE}).status_code == 200
    assert outbox.recipients == [NEW_EMAIL]


def test_wrong_codes(client: TestClient, eva_auth: Headers, rita: User, outbox: Outbox) -> None:
    detail_of(ask_email(client, eva_auth, NEW_EMAIL))
    code = outbox[0].code
    wrong = "000000" if code != "000000" else "111111"
    assert confirm_email(client, eva_auth, wrong).status_code == 400
    assert confirm_email(client, auth(rita), code).status_code == 400


# --- phone ---


@pytest.mark.parametrize(
    ("new_phone", "password", "status_code"),
    [
        pytest.param(NEW_PHONE, "wrong", 400, id="wrong password"),
        pytest.param("12", PASSWORD, 422, id="invalid phone"),
        pytest.param(PHONE, PASSWORD, 400, id="her own"),
        pytest.param(TAKEN_PHONE, PASSWORD, 409, id="of another client"),
    ],
)
@pytest.mark.usefixtures("rita")
def test_refused_new_phones(
    client: TestClient, eva_auth: Headers, new_phone: str, password: str, status_code: int
) -> None:
    assert change_phone(client, eva_auth, new_phone, password).status_code == status_code


def test_she_logs_in_with_the_new_phone_only(client: TestClient, eva_auth: Headers, outbox: Outbox) -> None:
    assert detail_of(change_phone(client, eva_auth, NEW_PHONE))["phone"] == NEW_PHONE
    [notice] = outbox
    assert notice.to == EMAIL
    assert "+351******003" in notice.body

    old = client.post("/v1/auth/login", json={"phone": PHONE, "password": PASSWORD})
    new = client.post("/v1/auth/login", json={"phone": NEW_PHONE, "password": PASSWORD})
    assert (old.status_code, new.status_code) == (401, 200)


def test_the_studio_changes_her_phone_too(client: TestClient, make_user: MakeUser) -> None:
    studio = make_user("Studio", password="studio-pass-1", role=UserRole.SUPER_ADMIN, instagram=None)
    detail_of(change_phone(client, auth(studio), "+351916333006", "studio-pass-1"))
