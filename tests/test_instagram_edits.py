"""Fixing an Instagram handle: in the pre-approved list or in the client's profile, both stay in step."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlmodel import Session

from bx_sch_4_nbs.database.models import PreApprovedInstagram, User
from tests.helpers import Headers, MakeUser, detail_of

LIST_URL = "/v1/admin/pre-approved-instagrams"


def pre_approve(api: TestClient, headers: Headers, **body: Any) -> dict[str, Any]:
    return detail_of(api.post(LIST_URL, json=body, headers=headers), 201)


def handles(client: TestClient, headers: Headers) -> set[str]:
    return {entry["instagram"] for entry in detail_of(client.get(LIST_URL, headers=headers))}


def fix_entry(client: TestClient, headers: Headers, entry_id: int, instagram: str) -> Response:
    return client.put(f"{LIST_URL}/{entry_id}", json={"instagram": instagram}, headers=headers)


def fix_client(client: TestClient, headers: Headers | None, client_id: int, instagram: str) -> Response:
    return client.put(f"/v1/admin/clients/{client_id}/instagram", json={"instagram": instagram}, headers=headers)


@pytest.fixture
def sara(client: TestClient, admin_auth: Headers) -> dict[str, Any]:
    """The list entry of a regular client, created with a typo in her handle."""
    return pre_approve(client, admin_auth, instagram="sara.typo", client={"name": "Sara"})


def test_fix_a_handle_without_an_account(client: TestClient, admin_auth: Headers) -> None:
    entry = pre_approve(client, admin_auth, instagram="typo.handle")
    fixed = detail_of(fix_entry(client, admin_auth, entry["id"], "@Fixed.Handle"))
    assert fixed["instagram"] == "fixed.handle"
    assert fixed["client_id"] is None
    assert handles(client, admin_auth) == {"fixed.handle"}


def test_fixing_the_entry_fixes_her_account(
    client: TestClient, session: Session, admin_auth: Headers, sara: dict[str, Any]
) -> None:
    fixed = detail_of(fix_entry(client, admin_auth, sara["id"], "sara.right"))
    assert fixed["client_id"] == sara["client_id"]
    account = session.get(User, sara["client_id"])
    assert account is not None
    assert account.instagram == "sara.right"


def test_fixing_her_account_fixes_the_entry(client: TestClient, admin_auth: Headers, sara: dict[str, Any]) -> None:
    detail = detail_of(fix_client(client, admin_auth, sara["client_id"], "sara.right"))
    assert detail["client"]["instagram"] == "sara.right"
    # So she can still check in.
    assert handles(client, admin_auth) == {"sara.right"}
    # The same handle again changes nothing.
    assert fix_client(client, admin_auth, sara["client_id"], "sara.right").status_code == 200


def test_handles_already_in_use(
    client: TestClient, session: Session, admin_auth: Headers, sara: dict[str, Any], make_user: MakeUser
) -> None:
    make_user("Other", instagram="taken.by.other")
    session.add(PreApprovedInstagram(instagram="taken.in.list"))
    session.commit()
    assert fix_client(client, admin_auth, sara["client_id"], "taken.by.other").status_code == 409
    assert fix_entry(client, admin_auth, sara["id"], "taken.in.list").status_code == 409
    account = session.get(User, sara["client_id"])
    assert account is not None
    assert account.instagram == "sara.typo"


def test_errors(client: TestClient, admin_auth: Headers, sara: dict[str, Any]) -> None:
    assert fix_client(client, admin_auth, sara["client_id"], "not valid").status_code == 422
    assert fix_client(client, admin_auth, 999999, "x.y").status_code == 404
    assert fix_entry(client, admin_auth, 999999, "x.y").status_code == 404
    assert fix_client(client, None, sara["client_id"], "x.y").status_code == 401
