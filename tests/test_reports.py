"""The reports of a year (GET /admin/reports), and the duration recorded when completing."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from bx_sch_4_nbs.config import settings
from bx_sch_4_nbs.database.models import Expense, User
from bx_sch_4_nbs.database.types import (
    AppointmentStatus,
    CancellationReason,
    ExpenseCategory,
    Service,
    TradeItem,
)
from tests.helpers import Headers, MakeAppointment, MakeUser, detail_of, studio_time

URL = "/v1/admin/reports"


def money(value: object) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def report(client: TestClient, headers: Headers, year: int) -> dict[str, Any]:
    return detail_of(client.get(URL, params={"year": year}, headers=headers))


def test_access_and_validation(client: TestClient, admin_auth: Headers) -> None:
    assert client.get(URL, params={"year": 1999}, headers=admin_auth).status_code == 422
    assert client.get(URL, params={"year": 2031}).status_code == 401


# --- one month with every kind of appointment (March 2031) ---


@pytest.fixture
def months(
    client: TestClient, ana: User, make_appointment: MakeAppointment, admin_auth: Headers
) -> dict[int, dict[str, Any]]:
    """The months of 2031, by number."""
    paid = datetime(2031, 1, 1)

    def march(day: int, status: AppointmentStatus, **fields: Any) -> None:
        values = {"service": Service.APPLICATION, "estimated_price": Decimal(45), **fields}
        make_appointment(ana, studio_time(date(2031, 3, day), 10), status=status, **values)

    march(10, AppointmentStatus.COMPLETED, final_price=Decimal(50), duration_minutes=200)
    march(12, AppointmentStatus.COMPLETED, service=Service.REMOVAL, final_price=Decimal(10))
    march(20, AppointmentStatus.NO_SHOW, deposit_paid_at=paid)
    cancelled = AppointmentStatus.CANCELLED
    march(25, cancelled, deposit_paid_at=paid, cancellation_reason=CancellationReason.CLIENT_LATE)
    march(26, cancelled, deposit_paid_at=paid, cancellation_reason=CancellationReason.CLIENT_EARLY)
    march(27, cancelled, cancellation_reason=CancellationReason.NOT_CONFIRMED)
    march(28, AppointmentStatus.SCHEDULED)
    march(29, AppointmentStatus.CONFIRMED, deposit_paid_at=paid)
    march(
        30,
        cancelled,
        deposit_paid_at=paid,
        deposit_refunded_at=paid,
        cancellation_reason=CancellationReason.BY_STUDIO,
    )
    # 31 March 23:30 UTC is already 1 April 00:30 in Lisbon (summer time).
    make_appointment(ana, datetime(2031, 3, 31, 23, 30), status=AppointmentStatus.COMPLETED, final_price=Decimal(40))

    detail = report(client, admin_auth, 2031)
    assert money(detail["deposit_amount"]) == settings.deposit_amount == Decimal(10)
    assert len(detail["months"]) == 12
    return {month["month"]: month for month in detail["months"]}


def test_income_of_the_month(months: dict[int, dict[str, Any]]) -> None:
    march = months[3]
    assert march["completed"] == 2
    # 200 recorded + the usual 60 of a removal.
    assert march["worked_minutes"] == 260
    assert money(march["services_revenue"]) == Decimal(60)
    # The no-show and the late cancellation.
    assert march["kept_deposits"] == 2
    assert money(march["kept_deposits_revenue"]) == Decimal(20)
    assert money(march["total_revenue"]) == Decimal(80)
    assert march["no_shows"] == 1
    assert march["cancellations"] == 4


def test_agenda_of_the_month(months: dict[int, dict[str, Any]]) -> None:
    march = months[3]
    # 2 completed + 1 scheduled + 1 confirmed, all of the same client; no cancellations or no-shows.
    assert march["booked_appointments"] == 4
    assert march["booked_clients"] == 1
    # The final prices (50 + 10) and the estimates (45 + 45).
    assert money(march["booked_value"]) == Decimal(150)
    # Only of what is still to complete: the confirmed one.
    assert march["deposits_received"] == 1
    assert money(march["deposits_received_amount"]) == Decimal(10)
    assert march["clients_to_complete"] == 1


def test_each_service_has_its_own_numbers(months: dict[int, dict[str, Any]]) -> None:
    by_service = {row["service"]: row for row in months[3]["by_service"]}
    assert by_service["Application"]["worked_minutes"] == 200
    assert by_service["Removal"]["completed"] == 1


def test_months_change_at_midnight_in_lisbon(months: dict[int, dict[str, Any]]) -> None:
    assert months[4]["completed"] == 1
    assert money(months[4]["total_revenue"]) == Decimal(40)


def test_an_empty_month_has_zeros(months: dict[int, dict[str, Any]]) -> None:
    assert months[6]["completed"] == 0
    assert money(months[6]["total_revenue"]) == Decimal(0)


# --- clients, days and averages (2032) ---


@pytest.fixture
def year(
    client: TestClient,
    session: Session,
    ana: User,
    make_user: MakeUser,
    make_appointment: MakeAppointment,
    admin_auth: Headers,
) -> dict[str, Any]:
    bia, cris = make_user("Bia"), make_user("Cris")

    def done(user: User, day: date, hour: int, price: int, minutes: int, **fields: Any) -> None:
        make_appointment(
            user,
            studio_time(day, hour),
            status=AppointmentStatus.COMPLETED,
            final_price=Decimal(price),
            duration_minutes=minutes,
            **fields,
        )

    # Ana twice on the same day and once more in January; Bia on a day that already counts.
    done(ana, date(2032, 1, 5), 10, 10, 60)
    done(ana, date(2032, 1, 5), 14, 40, 120)
    done(ana, date(2032, 1, 20), 10, 50, 180)
    done(bia, date(2032, 1, 20), 14, 30, 120)
    # A trade: left out of clients, days and hours.
    done(cris, date(2032, 1, 25), 10, 0, 120, service=Service.TRADING, trade_item=TradeItem.NAILS)
    done(ana, date(2032, 2, 3), 10, 40, 120)
    session.add(
        Expense(day=date(2032, 1, 15), description="Geis", category=ExpenseCategory.PRODUCTS, amount=Decimal(30))
    )
    session.commit()
    return report(client, admin_auth, 2032)


def test_averages_of_the_month(year: dict[str, Any]) -> None:
    january = year["months"][0]
    assert january["clients"] == 2
    assert january["days_worked"] == 2
    assert money(january["revenue_per_hour"]) == Decimal("16.25")  # 130 € / 8h
    assert money(january["average_per_client"]) == Decimal(65)
    assert money(january["average_per_day"]) == Decimal(65)
    assert money(january["cost_per_client"]) == Decimal(15)  # 30 € of expenses / 2
    assert money(january["profit_per_client"]) == Decimal(50)


def test_an_empty_month_has_no_averages(year: dict[str, Any]) -> None:
    march = year["months"][2]
    assert march["clients"] == 0
    averages = ("revenue_per_hour", "average_per_client", "average_per_day", "cost_per_client", "profit_per_client")
    # null, not 0.
    assert [march[name] for name in averages] == [None] * 5


def test_totals_of_the_year(year: dict[str, Any]) -> None:
    totals = year["totals"]
    # Joined, not added up: Ana came in January and in February.
    assert totals["clients"] == 2
    assert totals["days_worked"] == 3
    assert totals["completed"] == 5
    assert totals["trades"] == 1
    assert totals["worked_minutes"] == 600
    assert money(totals["total_revenue"]) == Decimal(170)
    assert money(totals["expenses"]) == Decimal(30)
    assert money(totals["profit"]) == Decimal(140)
    assert money(totals["revenue_per_hour"]) == Decimal(17)
    assert money(totals["average_per_client"]) == Decimal(85)
    assert money(totals["cost_per_client"]) == Decimal(15)
    assert money(totals["profit_per_client"]) == Decimal(70)


# --- the duration recorded when completing ---


@pytest.fixture
def complete_url(ana: User, now: datetime, make_appointment: MakeAppointment) -> str:
    """Completes a maintenance from 5 hours ago."""
    appointment = make_appointment(
        ana, now - timedelta(hours=5), status=AppointmentStatus.CONFIRMED, service=Service.MAINTENANCE
    )
    return f"/v1/admin/appointments/{appointment.id}/complete"


def test_complete_with_duration_and_notes(client: TestClient, complete_url: str, admin_auth: Headers) -> None:
    body = {"final_price": "50", "duration_minutes": 195, "notes": "  Chrome, loved it  "}
    detail = detail_of(client.post(complete_url, json=body, headers=admin_auth))
    assert detail["duration_minutes"] == 195
    assert detail["completion_notes"] == "Chrome, loved it"


def test_complete_without_duration_uses_the_usual_one(
    client: TestClient, complete_url: str, admin_auth: Headers
) -> None:
    detail = detail_of(client.post(complete_url, json={"final_price": "35"}, headers=admin_auth))
    assert detail["duration_minutes"] == 150
    assert detail["completion_notes"] is None


def test_complete_with_an_absurd_duration(client: TestClient, complete_url: str, admin_auth: Headers) -> None:
    body = {"final_price": "35", "duration_minutes": 5}
    assert client.post(complete_url, json=body, headers=admin_auth).status_code == 422
