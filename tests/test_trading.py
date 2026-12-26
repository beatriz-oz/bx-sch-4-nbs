"""Trades: nails or press-ons in exchange for something else, at no price. Apart from the money in the reports."""

from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from bx_sch_4_nbs.database.models import Appointment, Policy, User
from bx_sch_4_nbs.database.types import AppointmentStatus, Service, TradeItem
from bx_sch_4_nbs.helpers.common import to_studio_time
from tests.helpers import Headers, MakeAppointment, Outbox, api_time, detail_of, first_sheet

URL = "/v1/admin/appointments"
APPLICATION = {"service": "Application", "nail_size": "M", "nail_art_level": "Level 1", "estimated_price": "40"}


@pytest.fixture
def trade(ana: User, now: datetime, policy: Policy) -> dict[str, Any]:
    """A valid 2h trade of nails, in some months: each test changes what it needs."""
    return {
        "scheduled_at": api_time(now + timedelta(days=310)),
        "service": "Trading",
        "trade_item": "Nails",
        "duration_minutes": 120,
        "estimated_price": "0",
        "notes": "Photos of the studio for Instagram",
        "user_id": ana.id,
    }


def book(client: TestClient, headers: Headers, body: dict[str, Any], **changes: Any) -> Response:
    return client.post(URL, headers=headers, json={**body, **changes})


# --- booking and changing ---


def test_book_a_trade_of_nails(client: TestClient, trade: dict[str, Any], admin_auth: Headers, outbox: Outbox) -> None:
    # With the size and the art, for the history.
    detail = detail_of(book(client, admin_auth, trade, nail_size="L", nail_art_level="Level 2"), 201)
    assert float(detail["estimated_price"]) == 0
    assert detail["duration_minutes"] == 120
    assert detail["trade_item"] == "Nails"
    assert detail["deposit_required"] is False
    assert outbox[-1].body.startswith("Your appointment has been confirmed")


def test_book_a_trade_of_press_ons(client: TestClient, trade: dict[str, Any], admin_auth: Headers) -> None:
    detail = detail_of(book(client, admin_auth, trade, trade_item="Press-ons", duration_minutes=90), 201)
    assert detail["trade_item"] == "Press-ons"


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"trade_item": None}, id="without what is traded"),
        pytest.param({"duration_minutes": None}, id="without the duration"),
        pytest.param({"notes": None}, id="without notes"),
        pytest.param({"estimated_price": "10"}, id="with a price"),
        pytest.param({"trade_item": "Press-ons", "nail_size": "M"}, id="press-ons with a size"),
        pytest.param({"duration_minutes": 10}, id="under 15 minutes"),
        pytest.param({**APPLICATION, "trade_item": None}, id="another service with a duration"),
    ],
)
def test_invalid_trades(
    client: TestClient, trade: dict[str, Any], admin_auth: Headers, changes: dict[str, Any]
) -> None:
    assert book(client, admin_auth, trade, **changes).status_code == 422


def test_change_a_trade(client: TestClient, trade: dict[str, Any], admin_auth: Headers) -> None:
    url = f"{URL}/{detail_of(book(client, admin_auth, trade), 201)['id']}"
    shorter = {**trade, "duration_minutes": 90}
    del shorter["user_id"]
    assert detail_of(client.put(url, headers=admin_auth, json=shorter))["duration_minutes"] == 90

    # Turned into an application: nothing traded, and the usual 3 hours.
    application = {"scheduled_at": trade["scheduled_at"], **APPLICATION}
    detail = detail_of(client.put(url, headers=admin_auth, json=application))
    assert detail["trade_item"] is None
    assert detail["duration_minutes"] == 180


def test_clients_cannot_simulate_it(client: TestClient) -> None:
    assert client.get("/v1/prices/simulate", params={"service": "Trading"}).status_code == 422


# --- completing, reports and export ---


@pytest.fixture
def past(ana: User, now: datetime, make_appointment: MakeAppointment) -> Appointment:
    return make_appointment(
        ana,
        now - timedelta(days=3),
        status=AppointmentStatus.CONFIRMED,
        service=Service.TRADING,
        trade_item=TradeItem.PRESS_ONS,
        duration_minutes=150,
        estimated_price=0,
        notes="Trade",
    )


def test_complete_a_trade(client: TestClient, past: Appointment, admin_auth: Headers) -> None:
    url = f"{URL}/{past.id}/complete"
    assert client.post(url, headers=admin_auth, json={"final_price": "5.00"}).status_code == 409
    # Without a duration it keeps the planned one.
    assert detail_of(client.post(url, headers=admin_auth, json={"final_price": "0"}))["duration_minutes"] == 150


def test_reports_and_export_keep_trades_apart(
    client: TestClient, ana: User, past: Appointment, make_appointment: MakeAppointment, admin_auth: Headers
) -> None:
    make_appointment(
        ana,
        past.scheduled_at + timedelta(minutes=1),
        status=AppointmentStatus.COMPLETED,
        final_price=10,
        duration_minutes=60,
    )
    detail_of(client.post(f"{URL}/{past.id}/complete", headers=admin_auth, json={"final_price": "0"}))

    day = to_studio_time(past.scheduled_at).date()
    year = detail_of(client.get("/v1/admin/reports", headers=admin_auth, params={"year": day.year}))
    month = year["months"][day.month - 1]
    assert (month["trades"], month["trade_minutes"]) == (1, 150)
    [item] = month["trades_by_item"]
    assert (item["trade_item"], item["completed"]) == ("Press-ons", 1)
    # Not among the services, nor in the hours worked.
    assert [row["service"] for row in month["by_service"]] == ["Removal"]
    assert month["worked_minutes"] == 60

    params = {"start_date": str(day), "end_date": str(day)}
    sheet = first_sheet(client.get(f"{URL}/export", headers=admin_auth, params=params))
    assert sheet["E2"].value == "Troca (press-ons)"
