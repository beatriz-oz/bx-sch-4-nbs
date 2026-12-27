"""The studio corrects an appointment already completed (PUT /admin/appointments/{id}/completed)."""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlmodel import Session

from bx_sch_4_nbs.database.models import Appointment, BookedSlot, User
from bx_sch_4_nbs.database.types import AppointmentStatus, Service
from bx_sch_4_nbs.helpers.common import to_studio_time
from tests.helpers import Headers, MakeAppointment, detail_of


@pytest.fixture
def past(now: datetime) -> datetime:
    return (now - timedelta(days=400)).replace(second=0)


@pytest.fixture
def done(ana: User, past: datetime, make_appointment: MakeAppointment) -> Appointment:
    return make_appointment(
        ana,
        past,
        status=AppointmentStatus.COMPLETED,
        service=Service.MAINTENANCE,
        estimated_price=Decimal(30),
        final_price=Decimal(30),
        duration_minutes=150,
    )


def correct(
    client: TestClient, appointment_id: int | None, headers: Headers, when: datetime, **changes: Any
) -> Response:
    body = {
        "scheduled_at": to_studio_time(when).replace(tzinfo=None).isoformat(),
        "service": "Application",
        "nail_size": "L",
        "nail_art_level": "Level 2",
        "final_price": "45.00",
        "duration_minutes": 197,
        "completion_notes": "It was an application after all",
        **changes,
    }
    return client.put(f"/v1/admin/appointments/{appointment_id}/completed", json=body, headers=headers)


def test_everything_can_be_corrected(
    client: TestClient, done: Appointment, past: datetime, admin_auth: Headers
) -> None:
    detail = detail_of(correct(client, done.id, admin_auth, past))
    expected = {
        "service": "Application",
        "nail_size": "L",
        "nail_art_level": "Level 2",
        "final_price": "45.00",
        "duration_minutes": 197,
        "completion_notes": "It was an application after all",
        # Still completed, with the estimate as booked.
        "status": "Completed",
        "estimated_price": "30.00",
    }
    assert {key: detail[key] for key in expected} == expected


def test_the_charms_can_be_corrected(
    client: TestClient, done: Appointment, past: datetime, admin_auth: Headers
) -> None:
    assert detail_of(correct(client, done.id, admin_auth, past, extra_charms=4))["extra_charms"] == 4
    # Sent again without them: there were none.
    assert detail_of(correct(client, done.id, admin_auth, past))["extra_charms"] == 0


def test_a_removal_takes_no_charms(client: TestClient, done: Appointment, past: datetime, admin_auth: Headers) -> None:
    removal = {"service": "Removal", "nail_size": None, "nail_art_level": None, "extra_charms": 2}
    assert correct(client, done.id, admin_auth, past, **removal).status_code == 422


def test_moving_it_moves_its_booked_time(
    client: TestClient, session: Session, done: Appointment, past: datetime, admin_auth: Headers
) -> None:
    later = past + timedelta(days=1)
    detail_of(correct(client, done.id, admin_auth, later))
    assert session.get(BookedSlot, later) is not None
    assert session.get(BookedSlot, past) is None


def test_the_time_of_another_appointment_is_refused(
    client: TestClient,
    ana: User,
    done: Appointment,
    past: datetime,
    make_appointment: MakeAppointment,
    admin_auth: Headers,
) -> None:
    later = past + timedelta(days=1)
    make_appointment(ana, later, status=AppointmentStatus.COMPLETED)
    assert correct(client, done.id, admin_auth, later).status_code == 409


@pytest.mark.parametrize(
    ("changes", "status_code"),
    [
        pytest.param({"service": "Removal"}, 422, id="removal with a size"),
        pytest.param({"service": "Removal", "nail_size": None, "nail_art_level": None}, 200, id="removal"),
        pytest.param({"duration_minutes": 10}, 422, id="under 15 minutes"),
        pytest.param({"service": "Trading", "trade_item": "Nails", "notes": "trade"}, 422, id="trade with a price"),
    ],
)
def test_the_rules_of_each_service(
    client: TestClient,
    done: Appointment,
    past: datetime,
    admin_auth: Headers,
    changes: dict[str, Any],
    status_code: int,
) -> None:
    assert correct(client, done.id, admin_auth, past, **changes).status_code == status_code


def test_only_completed_ones_and_only_by_the_studio(
    client: TestClient,
    ana: User,
    now: datetime,
    done: Appointment,
    past: datetime,
    make_appointment: MakeAppointment,
    admin_auth: Headers,
    ana_auth: Headers,
) -> None:
    active = make_appointment(ana, now + timedelta(days=300))
    assert correct(client, active.id, admin_auth, past + timedelta(days=3)).status_code == 409
    assert correct(client, 999999, admin_auth, past).status_code == 404
    assert correct(client, done.id, ana_auth, past).status_code == 403
