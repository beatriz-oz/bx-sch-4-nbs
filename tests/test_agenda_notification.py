"""The "agenda is open" email is sent by a button, not when the month is published."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from tests.helpers import Headers, MakeUser, Outbox, detail_of

YEAR, MONTH = 2098, 3


def notify(client: TestClient, headers: Headers | None, month: int = MONTH) -> Response:
    return client.post(f"/v1/admin/published-months/{YEAR}/{month}/notify", headers=headers)


def agenda(client: TestClient, headers: Headers) -> dict[str, Any]:
    return detail_of(client.get("/v1/admin/agenda", params={"year": YEAR, "month": MONTH}, headers=headers))


@pytest.fixture(autouse=True)
def published(client: TestClient, admin_auth: Headers) -> dict[str, Any]:
    body = {"year": YEAR, "month": MONTH}
    return detail_of(client.post("/v1/admin/published-months", json=body, headers=admin_auth), 201)


def test_publishing_sends_nothing(
    client: TestClient, admin_auth: Headers, published: dict[str, Any], outbox: Outbox
) -> None:
    assert published["notified_at"] is None
    assert outbox == []
    detail = agenda(client, admin_auth)
    assert detail["published_at"] is not None
    assert detail["notified_at"] is None


def test_the_button_emails_the_subscribers_as_often_as_she_wants(
    client: TestClient, admin_auth: Headers, make_user: MakeUser, outbox: Outbox
) -> None:
    make_user("Ana", email="ana@studio-tests.pt")
    make_user("Bia", email="bia@studio-tests.pt")
    make_user("Carla", wants_agenda_emails=False)

    detail = detail_of(notify(client, admin_auth))
    assert detail["notified_at"] is not None
    assert detail["notified_clients"] == 2
    assert sorted(outbox.recipients) == ["ana@studio-tests.pt", "bia@studio-tests.pt"]
    assert "March 2098" in outbox[0].subject
    assert agenda(client, admin_auth)["notified_at"] is not None

    detail_of(notify(client, admin_auth))
    assert len(outbox) == 4


def test_a_month_not_published_and_access(
    client: TestClient, ana_auth: Headers, admin_auth: Headers, outbox: Outbox
) -> None:
    assert notify(client, admin_auth, MONTH + 1).status_code == 404
    assert notify(client, None).status_code == 401
    assert notify(client, ana_auth).status_code == 403
    assert outbox == []
