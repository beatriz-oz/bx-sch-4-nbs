"""The query behind the studio's list, and when a deposit counts as overdue."""

from datetime import date, datetime, timedelta

import pytest
from sqlmodel import Session

from bx_sch_4_nbs.database.models import User
from bx_sch_4_nbs.database.queries.schedule import is_deposit_overdue, list_appointments
from bx_sch_4_nbs.database.types import AppointmentStatus
from tests.helpers import MakeAppointment, MakeUser


@pytest.fixture(autouse=True)
def march(ana: User, make_user: MakeUser, make_appointment: MakeAppointment) -> None:
    # March 2030, before summer time: Lisbon = UTC.
    bia = make_user("Bia")
    make_appointment(ana, datetime(2030, 3, 12, 14))
    make_appointment(bia, datetime(2030, 3, 12, 10), status=AppointmentStatus.CONFIRMED)
    make_appointment(ana, datetime(2030, 3, 13, 10), status=AppointmentStatus.CANCELLED)
    make_appointment(bia, datetime(2030, 3, 15, 0, 30))
    make_appointment(ana, datetime(2030, 3, 11, 17))


def test_the_period_includes_both_ends_in_order(session: Session) -> None:
    rows = list_appointments(session, date(2030, 3, 12), date(2030, 3, 13))
    assert [appointment.scheduled_at for appointment, _ in rows] == [
        datetime(2030, 3, 12, 10),
        datetime(2030, 3, 12, 14),
        datetime(2030, 3, 13, 10),
    ]


def test_each_appointment_comes_with_its_own_client(session: Session) -> None:
    rows = list_appointments(session, date(2030, 3, 12), date(2030, 3, 13))
    assert all(user.id == appointment.user_id for appointment, user in rows)
    assert rows[0][1].instagram == "bia.test"


def test_filter_by_status(session: Session) -> None:
    rows = list_appointments(session, date(2030, 3, 1), date(2030, 3, 31), AppointmentStatus.SCHEDULED)
    assert [appointment.status for appointment, _ in rows] == [AppointmentStatus.SCHEDULED] * 3


@pytest.mark.parametrize(
    ("status", "days_waiting", "overdue"),
    [
        (AppointmentStatus.SCHEDULED, 3, True),
        (AppointmentStatus.SCHEDULED, 1, False),
        (AppointmentStatus.CONFIRMED, 3, False),
    ],
)
def test_deposit_overdue(
    ana: User, make_appointment: MakeAppointment, status: AppointmentStatus, days_waiting: int, overdue: bool
) -> None:
    now = datetime(2030, 3, 10, 12)
    appointment = make_appointment(ana, now, status=status, created_at=now - timedelta(days=days_waiting))
    assert is_deposit_overdue(appointment, now) is overdue
