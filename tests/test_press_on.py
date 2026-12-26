"""Press-ons: booked only by the studio, at the price she sets, without a deposit."""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from bx_sch_4_nbs.database.models import Appointment, User
from bx_sch_4_nbs.database.queries.schedule import is_deposit_overdue
from bx_sch_4_nbs.database.types import AppointmentStatus, Service
from bx_sch_4_nbs.helpers.common import to_studio_time
from tests.helpers import Headers, MakeAppointment, Outbox, api_time, detail_of, first_sheet

URL = "/v1/admin/appointments"


@pytest.fixture
def far(now: datetime) -> datetime:
    return now + timedelta(days=300)


@pytest.fixture
def past(ana: User, now: datetime, make_appointment: MakeAppointment) -> Appointment:
    return make_appointment(ana, now - timedelta(days=2), service=Service.PRESS_ON, status=AppointmentStatus.CONFIRMED)


@pytest.mark.usefixtures("policy")
class TestBooking:
    def book(self, client: TestClient, headers: Headers, user: User, when: datetime, **changes: Any) -> Response:
        body = {"scheduled_at": api_time(when), "service": "Press-on", "estimated_price": "38.00", "user_id": user.id}
        return client.post(URL, headers=headers, json={**body, **changes})

    def test_the_studio_books_it_without_a_deposit(
        self,
        client: TestClient,
        ana: User,
        far: datetime,
        admin_auth: Headers,
        ana_auth: Headers,
        outbox: Outbox,
    ) -> None:
        booked = detail_of(self.book(client, admin_auth, ana, far), 201)
        assert Decimal(booked["estimated_price"]) == Decimal(38)
        assert booked["duration_minutes"] == 180
        assert booked["deposit_required"] is False
        # Confirmed at once: the email asks for no deposit.
        assert outbox[-1].body.startswith("Your appointment has been confirmed")
        payments = detail_of(client.get("/v1/admin/payments", headers=admin_auth))
        assert payments["pending_deposits"] == []

        [listed] = detail_of(client.get("/v1/appointments", headers=ana_auth))
        assert listed["deposit_required"] is False
        assert listed["can_change"] is False

    def test_notes_are_optional_and_there_is_no_size(
        self, client: TestClient, ana: User, far: datetime, admin_auth: Headers
    ) -> None:
        sized = self.book(client, admin_auth, ana, far, nail_size="M", nail_art_level="Level 1")
        assert sized.status_code == 422
        assert self.book(client, admin_auth, ana, far, notes="Almond, nude with chrome").status_code == 201

    def test_an_application_still_needs_the_deposit(
        self, client: TestClient, ana: User, far: datetime, admin_auth: Headers
    ) -> None:
        application = {"service": "Application", "nail_size": "M", "nail_art_level": "Level 1"}
        booked = detail_of(self.book(client, admin_auth, ana, far, **application), 201)
        assert booked["deposit_required"] is True


def test_the_deposit_is_never_overdue(
    ana: User, now: datetime, far: datetime, make_appointment: MakeAppointment
) -> None:
    old = make_appointment(ana, far, service=Service.PRESS_ON, created_at=now - timedelta(days=30))
    assert not is_deposit_overdue(old, now)


def test_clients_cannot_book_or_simulate_it(client: TestClient, far: datetime, ana_auth: Headers) -> None:
    assert client.get("/v1/prices/simulate", params={"service": "Press-on"}).status_code == 422
    body = {"scheduled_at": api_time(far), "service": "Press-on"}
    assert client.post("/v1/appointments/estimate", headers=ana_auth, json=body).status_code == 422


def test_completing_reports_and_export(client: TestClient, past: Appointment, admin_auth: Headers) -> None:
    # The final price suggested is the one she set.
    estimate = detail_of(client.post(f"{URL}/{past.id}/estimate", headers=admin_auth, json={}))
    assert Decimal(estimate["price"]) == Decimal(40)
    body = {"final_price": "42.00", "duration_minutes": 170}
    detail_of(client.post(f"{URL}/{past.id}/complete", headers=admin_auth, json=body))

    day = to_studio_time(past.scheduled_at).date()
    year = detail_of(client.get("/v1/admin/reports", headers=admin_auth, params={"year": day.year}))
    [by_service] = year["months"][day.month - 1]["by_service"]
    assert by_service["service"] == "Press-on"
    assert Decimal(by_service["revenue"]) == Decimal(42)

    params = {"start_date": str(day), "end_date": str(day), "language": "pt"}
    sheet = first_sheet(client.get(f"{URL}/export", headers=admin_auth, params=params))
    assert sheet["E1"].value == "Serviço"
    assert sheet["E2"].value == "Press-on"


def test_press_ons_are_an_expense_category(client: TestClient, admin_auth: Headers) -> None:
    body = {"day": "2099-03-10", "description": "Press-on tips", "category": "Press-ons", "amount": "19.90"}
    detail_of(client.post("/v1/admin/expenses", headers=admin_auth, json=body), 201)
    year = detail_of(client.get("/v1/admin/reports", headers=admin_auth, params={"year": 2099}))
    [category] = year["months"][2]["expenses_by_category"]
    assert category["category"] == "Press-ons"
    assert Decimal(category["amount"]) == Decimal("19.90")
