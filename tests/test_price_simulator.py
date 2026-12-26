"""The public price simulator (GET /prices/simulate): no login, the same prices and rules as the booking."""

from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from bx_sch_4_nbs.database.queries.prices import calculate_price
from bx_sch_4_nbs.database.types import NailArtLevel, NailSize, Service
from tests.helpers import detail_of

URL = "/v1/prices/simulate"
APPLICATION = {"service": "Application", "nail_size": "L", "nail_art_level": "Level 2"}


def simulate(client: TestClient, **params: Any) -> dict[str, Any]:
    return detail_of(client.get(URL, params=params))


def extras_of(simulation: dict[str, Any]) -> list[str]:
    return [extra["description"] for extra in simulation["possible_extras"]]


def test_application(client: TestClient, session: Session) -> None:
    simulation = simulate(client, **APPLICATION, broken_nails=2)
    assert Decimal(simulation["estimated_price"]) == calculate_price(
        session,
        service=Service.APPLICATION,
        nail_size=NailSize.LARGE,
        nail_art_level=NailArtLevel.LEVEL_2,
        broken_nails=2,
    )
    assert simulation["note"] is None
    assert extras_of(simulation) == ["Extra charm"]


def test_nails_from_another_professional_may_need_a_removal(client: TestClient) -> None:
    extras = extras_of(simulate(client, **APPLICATION, has_other_professional_nails=True))
    assert len(extras) == 2
    assert "removal" in extras[0]


def test_maintenance_explains_the_days_rule(client: TestClient, session: Session) -> None:
    simulation = simulate(client, service="Maintenance", nail_size="M", nail_art_level="Level 1")
    assert Decimal(simulation["estimated_price"]) == calculate_price(
        session, service=Service.MAINTENANCE, nail_size=NailSize.MEDIUM, nail_art_level=NailArtLevel.LEVEL_1
    )
    assert simulation["service"] == "Maintenance"
    assert "days" in simulation["note"]


def test_removal_has_no_extras(client: TestClient, session: Session) -> None:
    simulation = simulate(client, service="Removal")
    assert Decimal(simulation["estimated_price"]) == calculate_price(
        session, service=Service.REMOVAL, nail_size=None, nail_art_level=None
    )
    assert extras_of(simulation) == []


@pytest.mark.parametrize(
    "params",
    [
        pytest.param({"service": "Other"}, id="booked only by the studio"),
        pytest.param({"service": "Application", "nail_size": "L"}, id="application without art level"),
        pytest.param({"service": "Removal", "nail_size": "L"}, id="removal with a size"),
        pytest.param({**APPLICATION, "broken_nails": 11}, id="more than 10 broken nails"),
        pytest.param({**APPLICATION, "nail_size": "XXXL"}, id="unknown size"),
    ],
)
def test_the_same_rules_as_the_booking(client: TestClient, params: dict[str, Any]) -> None:
    assert client.get(URL, params=params).status_code == 422
