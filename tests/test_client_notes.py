"""The studio's private notes about a client: seen by the studio, never by her."""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from bx_sch_4_nbs.database.models import User
from bx_sch_4_nbs.helpers.common import to_studio_time
from tests.helpers import Headers, MakeAppointment, detail_of

NOTE = "Pele sensível. Prefere formato amendoado."


def save_notes(client: TestClient, user_id: int | None, notes: str | None, headers: Headers) -> Response:
    return client.put(f"/v1/admin/clients/{user_id}/notes", json={"notes": notes}, headers=headers)


def test_notes_are_trimmed_and_shown_in_the_profile(client: TestClient, ana: User, admin_auth: Headers) -> None:
    assert detail_of(save_notes(client, ana.id, f"  {NOTE}  ", admin_auth))["studio_notes"] == NOTE
    assert detail_of(client.get(f"/v1/admin/clients/{ana.id}", headers=admin_auth))["studio_notes"] == NOTE


def test_only_the_studio_sees_them_with_the_appointments(
    client: TestClient,
    ana: User,
    now: datetime,
    make_appointment: MakeAppointment,
    admin_auth: Headers,
    ana_auth: Headers,
) -> None:
    appointment = make_appointment(ana, now + timedelta(days=200))
    detail_of(save_notes(client, ana.id, NOTE, admin_auth))

    day = str(to_studio_time(appointment.scheduled_at).date())
    params = {"start_date": day, "end_date": day}
    [row] = detail_of(client.get("/v1/admin/appointments", headers=admin_auth, params=params))
    assert row["client"]["studio_notes"] == NOTE

    for url in ("/v1/auth/me", "/v1/appointments"):
        response = client.get(url, headers=ana_auth)
        assert response.status_code == 200
        assert "studio_notes" not in response.text
        assert "amendoado" not in response.text


@pytest.mark.parametrize("empty", ["   ", None])
def test_clearing_them(client: TestClient, ana: User, admin_auth: Headers, empty: str | None) -> None:
    detail_of(save_notes(client, ana.id, NOTE, admin_auth))
    assert detail_of(save_notes(client, ana.id, empty, admin_auth))["studio_notes"] is None


def test_errors(client: TestClient, ana: User, admin_auth: Headers, ana_auth: Headers) -> None:
    assert save_notes(client, ana.id, "hack", ana_auth).status_code == 403
    assert save_notes(client, ana.id, "x" * 2001, admin_auth).status_code == 422
    assert save_notes(client, 999999, "x", admin_auth).status_code == 404
