"""The studio deletes a pending client added by mistake: no password and no appointments."""

from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from bx_sch_4_nbs.database.models import User
from bx_sch_4_nbs.database.types import AppointmentStatus
from tests.helpers import Headers, MakeAppointment, MakeUser, detail_of


def can_delete(client: TestClient, user_id: int | None, group: str, headers: Headers) -> bool:
    overview = detail_of(client.get("/v1/admin/clients/overview", params={"group": group}, headers=headers))
    [row] = [row for row in overview if row["id"] == user_id]
    return row["can_delete"]


def test_a_pending_client_who_never_booked(client: TestClient, make_user: MakeUser, admin_auth: Headers) -> None:
    noa_id = make_user("Noa", is_active=False).id
    url = f"/v1/admin/clients/{noa_id}"
    assert can_delete(client, noa_id, "pending", admin_auth) is True
    assert client.delete(url, headers=admin_auth).status_code == 200
    assert client.get(url, headers=admin_auth).status_code == 404
    overview = client.get("/v1/admin/clients/overview", params={"group": "pending"}, headers=admin_auth)
    assert detail_of(overview) == []


def test_a_registered_client_stays(client: TestClient, ana: User, admin_auth: Headers) -> None:
    assert can_delete(client, ana.id, "registered", admin_auth) is False
    assert client.delete(f"/v1/admin/clients/{ana.id}", headers=admin_auth).status_code == 409


def test_a_client_with_any_appointment_stays(
    client: TestClient, make_user: MakeUser, make_appointment: MakeAppointment, now: datetime, admin_auth: Headers
) -> None:
    zoe = make_user("Zoe", is_active=False)
    make_appointment(zoe, now - timedelta(days=40), status=AppointmentStatus.CANCELLED)
    assert can_delete(client, zoe.id, "pending", admin_auth) is False
    response = client.delete(f"/v1/admin/clients/{zoe.id}", headers=admin_auth)
    assert "history" in detail_of(response, 409)


def test_unknown_client_and_access(client: TestClient, ana: User, admin_auth: Headers, ana_auth: Headers) -> None:
    assert client.delete("/v1/admin/clients/999999", headers=admin_auth).status_code == 404
    assert client.delete(f"/v1/admin/clients/{ana.id}").status_code == 401
    assert client.delete(f"/v1/admin/clients/{ana.id}", headers=ana_auth).status_code == 403
