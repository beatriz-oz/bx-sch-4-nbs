"""The studio's expenses, and how they enter the reports."""

from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlmodel import Session

from bx_sch_4_nbs.database.queries import reports
from bx_sch_4_nbs.database.types import ExpenseCategory
from tests.helpers import Headers, detail_of

URL = "/v1/admin/expenses"
YEAR = 2099
GELS = {"day": f"{YEAR}-03-10", "description": "Géis", "category": "Products", "amount": "25.00"}


def add(client: TestClient, headers: Headers, **changes: Any) -> Response:
    return client.post(URL, headers=headers, json={**GELS, **changes})


def list_march(client: TestClient, headers: Headers) -> list[dict[str, Any]]:
    return detail_of(client.get(URL, headers=headers, params={"year": YEAR, "month": 3}))


@pytest.fixture
def gels(client: TestClient, admin_auth: Headers) -> dict[str, Any]:
    return detail_of(add(client, admin_auth, description="  Géis UV  "), 201)


@pytest.fixture
def others(client: TestClient, admin_auth: Headers) -> None:
    """More expenses: two in March (not in order) and one on 1 April."""
    detail_of(add(client, admin_auth, day=f"{YEAR}-03-31", category="Bills", amount="250.00"), 201)
    detail_of(add(client, admin_auth, day=f"{YEAR}-03-15", category="Material", amount="12.50"), 201)
    detail_of(add(client, admin_auth, day=f"{YEAR}-04-01", category="Bills", amount="40.00"), 201)


def test_a_client_cannot_add_expenses(client: TestClient, ana_auth: Headers) -> None:
    assert client.post(URL, headers=ana_auth, json={}).status_code == 403


@pytest.mark.parametrize(
    "change",
    [
        {"amount": "0"},
        {"amount": "-5"},
        {"amount": "1.234"},
        {"description": "   "},
        {"category": "Holidays"},
        {"notes": "x" * 1001},
    ],
    ids=["zero", "negative", "3 decimal places", "blank description", "unknown category", "notes too long"],
)
def test_invalid_expenses(client: TestClient, admin_auth: Headers, change: dict[str, str]) -> None:
    assert add(client, admin_auth, **change).status_code == 422


def test_create(gels: dict[str, Any]) -> None:
    assert gels["description"] == "Géis UV"
    assert gels["notes"] is None


def test_notes(client: TestClient, admin_auth: Headers, gels: dict[str, Any]) -> None:
    url = f"{URL}/{gels['id']}"
    saved = detail_of(client.put(url, headers=admin_auth, json={**GELS, "notes": "  Fatura 123\nLoja do Porto  "}))
    assert saved["notes"] == "Fatura 123\nLoja do Porto"
    assert list_march(client, admin_auth)[0]["notes"] == "Fatura 123\nLoja do Porto"
    assert detail_of(client.put(url, headers=admin_auth, json={**GELS, "notes": "   "}))["notes"] is None


@pytest.mark.usefixtures("gels", "others")
def test_the_list_of_a_month_is_by_day(client: TestClient, admin_auth: Headers) -> None:
    assert [expense["day"][8:] for expense in list_march(client, admin_auth)] == ["10", "15", "31"]


def test_change(client: TestClient, admin_auth: Headers, gels: dict[str, Any]) -> None:
    changed = client.put(f"{URL}/{gels['id']}", headers=admin_auth, json={**GELS, "amount": "30.00"})
    assert Decimal(detail_of(changed)["amount"]) == Decimal(30)
    assert client.put(f"{URL}/999999", headers=admin_auth, json=GELS).status_code == 404


@pytest.mark.usefixtures("others")
def test_the_report_follows_the_expenses(client: TestClient, admin_auth: Headers, gels: dict[str, Any]) -> None:
    def months() -> list[dict[str, Any]]:
        return detail_of(client.get("/v1/admin/reports", headers=admin_auth, params={"year": YEAR}))["months"]

    _, _, march, april, may, *_ = months()
    assert Decimal(march["expenses"]) == Decimal("287.50")
    assert {row["category"]: Decimal(row["amount"]) for row in march["expenses_by_category"]} == {
        "Products": Decimal(25),
        "Bills": Decimal(250),
        "Material": Decimal("12.50"),
    }
    assert Decimal(march["profit"]) == Decimal(march["total_revenue"]) - Decimal("287.50")
    assert Decimal(april["expenses"]) == Decimal(40)
    assert Decimal(may["expenses"]) == 0
    assert may["expenses_by_category"] == []

    url = f"{URL}/{gels['id']}"
    assert client.delete(url, headers=admin_auth).status_code == 200
    assert client.delete(url, headers=admin_auth).status_code == 404
    assert Decimal(months()[2]["expenses"]) == Decimal("262.50")


@pytest.mark.usefixtures("gels", "others")
def test_the_report_query(session: Session) -> None:
    march = reports.year_report(session, YEAR)[2]
    assert march.profit == march.total_revenue - Decimal("287.50")
    assert march.expenses_by_category[ExpenseCategory.BILLS] == Decimal(250)
