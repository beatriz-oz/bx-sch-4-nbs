"""The studio's client search, the client's own appointments, and her profile (PATCH /auth/me)."""

from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlmodel import Session

from bx_sch_4_nbs.database.models import User
from bx_sch_4_nbs.database.queries.users import list_agenda_subscribers
from tests.helpers import Headers, MakeAppointment, MakeUser, auth, detail_of


@pytest.fixture
def carlota(make_user: MakeUser) -> User:
    return make_user(
        "Carlota", last_name="Zebedeu", instagram="carlota.zz", email="carlota@zz.com", phone="+351913000222"
    )


@pytest.fixture
def carlota_auth(carlota: User) -> Headers:
    return auth(carlota)


@pytest.fixture
def dora(make_user: MakeUser) -> User:
    return make_user("Dora", last_name="Zebedeu", instagram="dora.zz", email="dora@zz.com", phone="+351913000333")


# --- the studio searches her clients ---


def search(client: TestClient, term: str, headers: Headers) -> Response:
    return client.get("/v1/admin/clients", params={"search": term}, headers=headers)


@pytest.mark.parametrize(
    ("term", "names"),
    [
        pytest.param("Zebedeu", {"Carlota", "Dora"}, id="last name"),
        pytest.param("arlot", {"Carlota"}, id="part of the name"),
        pytest.param("@dora.zz", {"Dora"}, id="Instagram with @"),
        pytest.param("dora.zz", {"Dora"}, id="Instagram without @"),
        pytest.param("carlota@zz.com", {"Carlota"}, id="exact email"),
        pytest.param("+351913000333", {"Dora"}, id="exact phone"),
        pytest.param("carlota@zz", set(), id="part of the email: it is encrypted"),
        pytest.param("Scooby", set(), id="never the studio itself"),
    ],
)
@pytest.mark.usefixtures("carlota", "dora")
def test_search(client: TestClient, admin_auth: Headers, term: str, names: set[str]) -> None:
    assert {row["name"] for row in detail_of(search(client, term, admin_auth))} == names


@pytest.mark.usefixtures("carlota")
def test_search_shows_the_contacts(client: TestClient, admin_auth: Headers) -> None:
    [row] = detail_of(search(client, "Carlota", admin_auth))
    assert row["email"] == "carlota@zz.com"
    assert row["phone"] == "+351913000222"


def test_search_access_and_validation(client: TestClient, admin_auth: Headers, carlota_auth: Headers) -> None:
    assert search(client, "Z", admin_auth).status_code == 422
    assert search(client, "Zebedeu", carlota_auth).status_code == 403


# --- her appointments ---


def test_she_sees_only_her_own_appointments_the_latest_first(
    client: TestClient,
    carlota: User,
    dora: User,
    carlota_auth: Headers,
    now: datetime,
    make_appointment: MakeAppointment,
) -> None:
    old = make_appointment(carlota, now - timedelta(days=20))
    upcoming = make_appointment(carlota, now + timedelta(days=5))
    make_appointment(dora, now + timedelta(days=6))

    rows = detail_of(client.get("/v1/appointments", headers=carlota_auth))
    assert [row["id"] for row in rows] == [upcoming.id, old.id]
    # Booked by the studio: the policies were not accepted on the site.
    assert rows[0]["policies_accepted_at"] is None


def test_appointments_need_a_login(client: TestClient) -> None:
    assert client.get("/v1/appointments").status_code == 401


# --- her profile ---


def change_profile(client: TestClient, headers: Headers, **changes: Any) -> Response:
    return client.patch("/v1/auth/me", json=changes, headers=headers)


def test_agenda_emails_can_be_turned_off_and_on(
    client: TestClient, session: Session, carlota: User, carlota_auth: Headers
) -> None:
    assert detail_of(client.get("/v1/auth/me", headers=carlota_auth))["wants_agenda_emails"] is True
    assert list_agenda_subscribers(session) == [carlota]
    assert detail_of(change_profile(client, carlota_auth, wants_agenda_emails=False))["wants_agenda_emails"] is False
    assert list_agenda_subscribers(session) == []
    assert detail_of(change_profile(client, carlota_auth, wants_agenda_emails=True))["wants_agenda_emails"] is True


def test_change_the_name(client: TestClient, carlota_auth: Headers) -> None:
    detail = detail_of(change_profile(client, carlota_auth, name="  Carla ", last_name="Sousa"))
    assert (detail["name"], detail["last_name"]) == ("Carla", "Sousa")
    assert detail["wants_agenda_emails"] is True


def test_change_the_instagram(client: TestClient, carlota_auth: Headers) -> None:
    detail = detail_of(change_profile(client, carlota_auth, instagram="@Carlota.Nails"))
    assert detail["instagram"] == "carlota.nails"


@pytest.mark.usefixtures("dora")
def test_the_instagram_of_another_account_is_refused(client: TestClient, carlota_auth: Headers) -> None:
    assert change_profile(client, carlota_auth, instagram="dora.zz").status_code == 409
    assert detail_of(client.get("/v1/auth/me", headers=carlota_auth))["instagram"] == "carlota.zz"


@pytest.mark.parametrize("changes", [{}, {"name": "   "}, {"instagram": "a b"}], ids=["empty", "blank name", "bad @"])
def test_invalid_profile_changes(client: TestClient, carlota_auth: Headers, changes: dict[str, str]) -> None:
    assert change_profile(client, carlota_auth, **changes).status_code == 422
