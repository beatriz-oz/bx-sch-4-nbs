"""After the appointment: recalculating the price, completing it and recording a no-show."""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlmodel import Session, select

from bx_sch_4_nbs.database.models import AddonPrice, Appointment, NailArtPrice, ServicePrice, User
from bx_sch_4_nbs.database.queries.prices import estimate_price
from bx_sch_4_nbs.database.types import (
    Addon,
    AppointmentStatus,
    CancellationReason,
    NailArtLevel,
    NailSize,
    Service,
)
from tests.helpers import Headers, MakeAppointment, detail_of

URL = "/v1/admin/appointments"


@pytest.fixture
def confirmed(ana: User, now: datetime, make_appointment: MakeAppointment) -> Appointment:
    """A paid application (M, level 1, one broken nail) from 2 hours ago."""
    return make_appointment(
        ana,
        now - timedelta(hours=2),
        service=Service.APPLICATION,
        broken_nails=1,
        status=AppointmentStatus.CONFIRMED,
        deposit_paid_at=now - timedelta(days=5),
    )


@pytest.fixture
def removal(ana: User, now: datetime, make_appointment: MakeAppointment) -> Appointment:
    return make_appointment(ana, now - timedelta(hours=4))


@pytest.fixture
def future(ana: User, now: datetime, make_appointment: MakeAppointment) -> Appointment:
    return make_appointment(ana, now + timedelta(hours=48), service=Service.APPLICATION)


class Prices:
    """The price table, read straight from the database."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def addon(self, addon: Addon) -> Decimal:
        return self.session.exec(select(AddonPrice).where(AddonPrice.addon == addon)).one().amount

    def art(self, level: NailArtLevel) -> Decimal:
        return self.session.exec(select(NailArtPrice).where(NailArtPrice.nail_art_level == level)).one().amount

    def service(self, service: Service, size: NailSize | None = None) -> Decimal:
        query = select(ServicePrice).where(ServicePrice.service == service, ServicePrice.nail_size == size)
        return self.session.exec(query).one().amount


@pytest.fixture
def prices(session: Session) -> Prices:
    return Prices(session)


# --- recalculating the price (saves nothing) ---


def test_estimate_without_changes_is_the_price_of_the_booking(
    client: TestClient, confirmed: Appointment, admin_auth: Headers, prices: Prices
) -> None:
    detail = detail_of(client.post(f"{URL}/{confirmed.id}/estimate", json={}, headers=admin_auth))
    expected = (
        prices.service(Service.APPLICATION, NailSize.MEDIUM)
        + prices.art(NailArtLevel.LEVEL_1)
        + prices.addon(Addon.BROKEN_NAIL)
    )
    assert Decimal(str(detail["price"])) == expected


def test_estimate_with_art_charms_nails_and_removal(
    client: TestClient, session: Session, confirmed: Appointment, admin_auth: Headers, prices: Prices
) -> None:
    changes = {"nail_art_level": "Level 3", "extra_charms": 3, "broken_nails": 2, "complete_removal": True}
    detail = detail_of(client.post(f"{URL}/{confirmed.id}/estimate", json=changes, headers=admin_auth))
    expected = (
        prices.service(Service.APPLICATION, NailSize.MEDIUM)
        + prices.art(NailArtLevel.LEVEL_3)
        + prices.addon(Addon.BROKEN_NAIL) * 2
        + prices.addon(Addon.EXTRA_CHARM) * 3
        + prices.service(Service.REMOVAL)
    )
    assert Decimal(str(detail["price"])) == expected
    session.refresh(confirmed)
    assert confirmed.final_price is None


def test_estimate_of_a_removal_ignores_the_charms(
    client: TestClient, removal: Appointment, admin_auth: Headers, prices: Prices
) -> None:
    detail = detail_of(client.post(f"{URL}/{removal.id}/estimate", json={"extra_charms": 5}, headers=admin_auth))
    assert Decimal(str(detail["price"])) == prices.service(Service.REMOVAL)


def test_estimate_of_another_service(
    client: TestClient, removal: Appointment, admin_auth: Headers, prices: Prices
) -> None:
    """Booked as a removal, but it was a maintenance: it needs the size and the nail art."""
    url = f"{URL}/{removal.id}/estimate"
    changes = {"service": "Maintenance", "nail_size": "L", "nail_art_level": "Level 2", "extra_charms": 2}
    detail = detail_of(client.post(url, json=changes, headers=admin_auth))
    expected = (
        prices.service(Service.MAINTENANCE, NailSize.LARGE)
        + prices.art(NailArtLevel.LEVEL_2)
        + prices.addon(Addon.EXTRA_CHARM) * 2
    )
    assert Decimal(str(detail["price"])) == expected
    assert client.post(url, json={"service": "Maintenance"}, headers=admin_auth).status_code == 409


def test_estimate_errors(client: TestClient, confirmed: Appointment, admin_auth: Headers) -> None:
    assert client.post(f"{URL}/999999/estimate", json={}, headers=admin_auth).status_code == 404
    negative = {"extra_charms": -1}
    assert client.post(f"{URL}/{confirmed.id}/estimate", json=negative, headers=admin_auth).status_code == 422


def test_the_clients_estimate_lists_the_extras_without_adding_them(
    session: Session, ana: User, now: datetime, prices: Prices
) -> None:
    assert ana.id is not None
    estimate = estimate_price(
        session,
        user_id=ana.id,
        scheduled_at=now + timedelta(days=10),
        service=Service.APPLICATION,
        nail_size=NailSize.MEDIUM,
        nail_art_level=NailArtLevel.LEVEL_1,
        broken_nails=1,
        has_other_professional_nails=True,
    )
    assert estimate.estimated_price == (
        prices.service(Service.APPLICATION, NailSize.MEDIUM)
        + prices.art(NailArtLevel.LEVEL_1)
        + prices.addon(Addon.BROKEN_NAIL)
    )
    assert len(estimate.possible_extras) == 2


# --- completing ---


def complete(client: TestClient, appointment: Appointment, headers: Headers, **body: Any) -> Response:
    return client.post(f"{URL}/{appointment.id}/complete", json=body, headers=headers)


def test_complete_a_confirmed_appointment(client: TestClient, confirmed: Appointment, admin_auth: Headers) -> None:
    detail = detail_of(complete(client, confirmed, admin_auth, final_price="55.50"))
    assert detail["status"] == "Completed"
    assert Decimal(str(detail["final_price"])) == Decimal("55.50")
    assert complete(client, confirmed, admin_auth, final_price="55.50").status_code == 409


def test_completing_saves_what_was_really_done(
    client: TestClient, session: Session, confirmed: Appointment, admin_auth: Headers
) -> None:
    done = {
        "nail_art_level": "Level 3",
        "broken_nails": 0,
        "extra_charms": 4,
        "has_other_professional_nails": True,
    }
    detail = detail_of(complete(client, confirmed, admin_auth, final_price="57", **done))
    assert {key: detail[key] for key in done} == done
    session.refresh(confirmed)
    assert confirmed.extra_charms == 4
    assert confirmed.nail_art_level == NailArtLevel.LEVEL_3


def test_completing_without_details_keeps_the_ones_booked(
    client: TestClient, confirmed: Appointment, admin_auth: Headers
) -> None:
    detail = detail_of(complete(client, confirmed, admin_auth, final_price="55.50"))
    assert detail["nail_art_level"] == "Level 1"
    assert detail["broken_nails"] == 1
    assert detail["extra_charms"] == 0


def test_a_removal_takes_no_charms(client: TestClient, removal: Appointment, admin_auth: Headers) -> None:
    assert complete(client, removal, admin_auth, final_price="10", extra_charms=2).status_code == 409


def test_complete_without_a_deposit_and_for_free(client: TestClient, removal: Appointment, admin_auth: Headers) -> None:
    detail = detail_of(complete(client, removal, admin_auth, final_price="0"))
    assert detail["status"] == "Completed"
    assert detail["deposit_overdue"] is False


def test_complete_before_it_starts_or_when_cancelled(
    client: TestClient,
    ana: User,
    now: datetime,
    future: Appointment,
    make_appointment: MakeAppointment,
    admin_auth: Headers,
) -> None:
    cancelled = make_appointment(
        ana,
        now - timedelta(hours=5),
        status=AppointmentStatus.CANCELLED,
        cancellation_reason=CancellationReason.BY_STUDIO,
    )
    assert complete(client, future, admin_auth, final_price="40").status_code == 409
    assert complete(client, cancelled, admin_auth, final_price="40").status_code == 409


@pytest.mark.parametrize(
    "body", [{}, {"final_price": "-1"}, {"final_price": "10.555"}], ids=["no price", "negative", "3 decimal places"]
)
def test_complete_with_an_invalid_price(
    client: TestClient, removal: Appointment, admin_auth: Headers, body: dict[str, str]
) -> None:
    assert complete(client, removal, admin_auth, **body).status_code == 422


def test_complete_access_and_unknown(
    client: TestClient, removal: Appointment, admin_auth: Headers, ana_auth: Headers
) -> None:
    assert client.post(f"{URL}/999999/complete", json={"final_price": "40"}, headers=admin_auth).status_code == 404
    assert complete(client, removal, ana_auth, final_price="40").status_code == 403


# --- no-show ---


def test_no_show(client: TestClient, removal: Appointment, admin_auth: Headers) -> None:
    detail = detail_of(client.post(f"{URL}/{removal.id}/no-show", headers=admin_auth))
    assert detail["status"] == "No_show"
    assert detail["final_price"] is None
    assert detail["refund_due"] is False
    assert client.post(f"{URL}/{removal.id}/no-show", headers=admin_auth).status_code == 409


def test_no_show_before_it_starts_or_by_a_client(
    client: TestClient, future: Appointment, admin_auth: Headers, ana_auth: Headers
) -> None:
    assert client.post(f"{URL}/{future.id}/no-show", headers=admin_auth).status_code == 409
    assert client.post(f"{URL}/{future.id}/no-show", headers=ana_auth).status_code == 403
