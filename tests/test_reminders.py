"""The reminder of the day before: who gets it, and what sending it changes."""

from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlmodel import Session

from bx_sch_4_nbs.database.models import BookedSlot, User
from bx_sch_4_nbs.database.queries.schedule import appointments_needing_reminder, mark_reminder_sent
from bx_sch_4_nbs.database.types import AppointmentStatus
from bx_sch_4_nbs.helpers.security import required_email
from bx_sch_4_nbs.scripts.process_appointments import process_reminders
from tests.helpers import MakeAppointment, Outbox

NOW = datetime(2030, 1, 10, 12)


@pytest.mark.parametrize(
    ("hours", "fields", "needed"),
    [
        pytest.param(23, {}, True, id="in 23h"),
        pytest.param(24, {}, True, id="in exactly 24h"),
        pytest.param(10, {"status": AppointmentStatus.CONFIRMED}, True, id="confirmed, in 10h"),
        pytest.param(25, {}, False, id="in 25h"),
        pytest.param(20, {"reminder_sent_at": NOW}, False, id="already reminded"),
        pytest.param(20, {"status": AppointmentStatus.CANCELLED}, False, id="cancelled"),
        pytest.param(-1, {}, False, id="already happened"),
    ],
)
def test_who_needs_a_reminder(
    session: Session, ana: User, make_appointment: MakeAppointment, hours: int, fields: dict[str, Any], needed: bool
) -> None:
    appointment = make_appointment(ana, NOW + timedelta(hours=hours), **fields)
    assert appointments_needing_reminder(session, NOW) == ([appointment] if needed else [])


def test_marking_it_sent_keeps_the_appointment_and_its_time(
    session: Session, ana: User, make_appointment: MakeAppointment
) -> None:
    appointment = make_appointment(ana, NOW + timedelta(hours=20))
    mark_reminder_sent(session, appointment, NOW)
    session.refresh(appointment)
    assert appointment.reminder_sent_at == NOW
    assert appointment.status == AppointmentStatus.SCHEDULED
    assert session.get(BookedSlot, appointment.scheduled_at) is not None


def test_the_job_sends_each_reminder_once(
    session: Session, ana: User, make_appointment: MakeAppointment, outbox: Outbox
) -> None:
    make_appointment(ana, NOW + timedelta(hours=20))
    assert process_reminders(session, NOW) == 1
    assert process_reminders(session, NOW) == 0
    assert outbox.recipients == [required_email(ana.email_encrypted)]


def test_a_reminder_that_failed_is_tried_again(
    session: Session, ana: User, make_appointment: MakeAppointment, outbox: Outbox
) -> None:
    appointment = make_appointment(ana, NOW + timedelta(hours=20))
    outbox.server_is_down = True
    assert process_reminders(session, NOW) == 0
    assert appointment.reminder_sent_at is None
    outbox.server_is_down = False
    assert process_reminders(session, NOW) == 1
