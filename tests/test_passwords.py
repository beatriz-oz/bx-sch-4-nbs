"""Changing the password while logged in, and choosing a new one with a code sent by email."""

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlmodel import Session, select

from bx_sch_4_nbs.config import settings
from bx_sch_4_nbs.database.models import User, VerificationCode
from bx_sch_4_nbs.database.types import UserRole
from tests.helpers import Headers, MakeUser, Outbox, auth, bearer, detail_of

PHONE, EMAIL = "+351915222001", "dora@studio-tests.pt"
OLD, NEW = "old-password-1", "new-password-1"


@pytest.fixture
def dora(make_user: MakeUser) -> User:
    return make_user("Dora", email=EMAIL, phone=PHONE, password=OLD)


@pytest.fixture
def nina(make_user: MakeUser) -> User:
    """A client without a password yet."""
    return make_user("Nina", phone="+351915222003", is_active=False)


@pytest.fixture
def other_device(dora: User) -> Headers:
    """A login from 10 seconds ago: the session of another device, opened before the change."""
    issued = datetime.now(tz=UTC) - timedelta(seconds=10)
    payload = {"sub": str(dora.id), "iat": issued, "exp": issued + timedelta(hours=1), "purpose": "access"}
    return {"Authorization": f"Bearer {jwt.encode(payload, settings.jwt_secret_key, settings.jwt_algorithm)}"}


def login(client: TestClient, password: str, phone: str = PHONE) -> Response:
    return client.post("/v1/auth/login", json={"phone": phone, "password": password})


def change(client: TestClient, headers: Headers | None, current: str, new: str) -> Response:
    body = {"current_password": current, "new_password": new}
    return client.post("/v1/auth/me/password", headers=headers, json=body)


def is_logged_in(client: TestClient, headers: Headers) -> bool:
    return client.get("/v1/auth/me", headers=headers).status_code == 200


def assert_new_password_works(client: TestClient, response: Response, other_device: Headers, outbox: Outbox) -> None:
    """The answer logs her in, the other devices are logged out, and she gets a notice by email."""
    assert is_logged_in(client, bearer(response))
    assert not is_logged_in(client, other_device)
    assert login(client, OLD).status_code == 401
    assert login(client, NEW).status_code == 200
    assert outbox[-1].to == EMAIL
    assert outbox[-1].subject.startswith("Your password was changed")


# --- changing it, logged in ---


def test_change(client: TestClient, other_device: Headers, outbox: Outbox) -> None:
    assert is_logged_in(client, other_device)
    response = change(client, bearer(login(client, OLD)), OLD, NEW)
    assert_new_password_works(client, response, other_device, outbox)
    assert len(outbox) == 1


@pytest.mark.parametrize(
    ("current", "new", "status_code"),
    [
        # 400 and not 401: she stays logged in.
        pytest.param("wrong", NEW, 400, id="wrong current password"),
        pytest.param(OLD, "short", 422, id="under 8 characters"),
        pytest.param(OLD, OLD, 400, id="the same one"),
    ],
)
def test_refused_changes(client: TestClient, dora: User, current: str, new: str, status_code: int) -> None:
    assert change(client, auth(dora), current, new).status_code == status_code


def test_change_needs_a_login_and_a_password(client: TestClient, nina: User) -> None:
    assert change(client, None, OLD, NEW).status_code == 401
    assert change(client, auth(nina), "anything", NEW).status_code == 409


def test_the_studio_changes_hers_too(client: TestClient, make_user: MakeUser) -> None:
    studio = make_user("Studio", phone="+351915222002", password=OLD, role=UserRole.SUPER_ADMIN, instagram=None)
    detail_of(change(client, auth(studio), OLD, NEW))
    assert login(client, NEW, "+351915222002").status_code == 200


# --- forgotten ---


def forgot(client: TestClient, phone: str = PHONE) -> Response:
    return client.post("/v1/auth/password/forgot", json={"phone": phone})


def reset(client: TestClient, code: str, phone: str = PHONE) -> Response:
    return client.post("/v1/auth/password/reset", json={"phone": phone, "code": code, "password": NEW})


def wrong_code(code: str) -> str:
    return "000000" if code != "000000" else "111111"


@pytest.fixture
def code(client: TestClient, dora: User, outbox: Outbox) -> str:
    assert forgot(client).status_code == 200
    assert outbox.recipients == [EMAIL]
    return outbox[0].code


@pytest.mark.usefixtures("dora", "nina")
def test_the_answer_never_says_if_the_phone_has_an_account(client: TestClient, outbox: Outbox) -> None:
    answers = [forgot(client), forgot(client, "+351915222999"), forgot(client, "+351915222003")]
    assert [answer.status_code for answer in answers] == [200, 200, 200]
    assert "If this phone belongs to an account with a password" in answers[0].text
    assert answers[0].json() == answers[1].json() == answers[2].json()
    assert outbox.recipients == [EMAIL]


@pytest.mark.usefixtures("code")
def test_asking_again_at_once_and_invalid_phones(client: TestClient) -> None:
    assert forgot(client).status_code == 429
    assert forgot(client, "12").status_code == 422


def test_reset(
    client: TestClient, session: Session, dora: User, code: str, other_device: Headers, outbox: Outbox
) -> None:
    assert_new_password_works(client, reset(client, code), other_device, outbox)
    # The code works only once, and none is left waiting.
    assert reset(client, code).status_code == 400
    assert session.exec(select(VerificationCode).where(VerificationCode.user_id == dora.id)).all() == []


@pytest.mark.usefixtures("nina")
def test_refused_codes(client: TestClient, code: str) -> None:
    assert reset(client, wrong_code(code)).status_code == 400
    assert reset(client, code, "+351915222003").status_code == 400


def test_after_5_wrong_tries_the_right_code_is_refused_too(client: TestClient, session: Session, code: str) -> None:
    for _ in range(5):
        assert reset(client, wrong_code(code)).status_code == 400
    assert reset(client, code).status_code == 400
    assert session.exec(select(VerificationCode)).one().attempts == 5


def test_the_studio_can_ask_for_a_code_too(client: TestClient, make_user: MakeUser, outbox: Outbox) -> None:
    make_user(
        "Studio",
        email="studio@studio-tests.pt",
        phone="+351915222002",
        password=OLD,
        role=UserRole.SUPER_ADMIN,
        instagram=None,
    )
    assert forgot(client, "+351915222002").status_code == 200
    assert outbox.recipients == ["studio@studio-tests.pt"]
