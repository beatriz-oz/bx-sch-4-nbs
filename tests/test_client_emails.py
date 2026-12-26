"""The client emails written by Scooby: booking, confirmation and reminder (and the address in them)."""

from datetime import date, datetime

import pytest

from bx_sch_4_nbs.config import settings
from bx_sch_4_nbs.helpers import email
from tests.helpers import Outbox

TO = "ana@studio-tests.pt"
WHEN = "25/11/2026 17:00"
CONFIRMED = "Your appointment has been confirmed for 25/11/2026 at 17:00."
BOOKED = "Thank you for booking with Nails by Scooby✨"


@pytest.fixture(autouse=True)
def no_payment_details(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever the .env of this computer has."""
    monkeypatch.setattr(settings, "payment_mbway", "")
    monkeypatch.setattr(settings, "payment_revolut", "")


def assert_address_and_sign_off(body: str) -> None:
    assert "Rua de Passos Manuel 228, 3rd floor, left" in body
    assert body.endswith("See you there! 🌸\n\n~Scooby")


def test_booking_received(outbox: Outbox) -> None:
    email.send_booking_received(TO, WHEN)
    [message] = outbox
    assert message.to == TO
    assert message.body.startswith(BOOKED)
    assert "reserved for 25/11/2026 at 17:00." in message.body
    assert "a €10 deposit is required" in message.body
    # The confirmation rule has its own paragraph.
    instructions = "Write down your instagram @ on the transfer description.\n\nThe appointment is only confirmed"
    assert instructions in message.body
    assert "Bolhão" in message.body
    assert "PR. D. João I" in message.body
    assert_address_and_sign_off(message.body)


def test_booking_received_without_payment_details_points_to_instagram(outbox: Outbox) -> None:
    email.send_booking_received(TO, WHEN)
    assert "details on Instagram" in outbox[0].body


def test_booking_received_with_the_payment_details(outbox: Outbox, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "payment_mbway", "911111111")
    monkeypatch.setattr(settings, "payment_revolut", "@example.revolut")
    email.send_booking_received(TO, WHEN)
    assert "You can send it via MB Way to 911111111 or Revolut to @example.revolut." in outbox[0].body


def test_appointment_confirmed(outbox: Outbox) -> None:
    email.send_appointment_confirmed(TO, WHEN)
    [message] = outbox
    assert message.body.startswith(CONFIRMED)
    assert f"{settings.frontend_url}/appointments" in message.body
    assert_address_and_sign_off(message.body)


def test_registering_the_deposit_sends_the_confirmation(outbox: Outbox) -> None:
    email.send_deposit_confirmation(TO, WHEN)
    assert outbox[0].body.startswith(CONFIRMED)


@pytest.mark.parametrize(
    ("deposit_required", "deposit_paid", "start"),
    [
        pytest.param(True, False, BOOKED, id="deposit to pay"),
        pytest.param(True, True, CONFIRMED, id="deposit paid"),
        pytest.param(False, False, CONFIRMED, id="no deposit needed"),
    ],
)
def test_booked_by_the_studio(outbox: Outbox, deposit_required: bool, deposit_paid: bool, start: str) -> None:
    email.send_booked_by_studio_notification(TO, WHEN, deposit_required, deposit_paid)
    assert outbox[0].body.startswith(start)


def test_reminder_for_tomorrow(outbox: Outbox) -> None:
    assert email.send_attendance_reminder(TO, datetime(2026, 11, 25, 10), date(2026, 11, 24)) is True
    [message] = outbox
    assert message.subject == "Your appointment is coming up! ✨"
    assert "we have an appointment tomorrow at 10:00." in message.body
    assert_address_and_sign_off(message.body)


def test_reminder_for_another_day_says_the_date(outbox: Outbox) -> None:
    email.send_attendance_reminder(TO, datetime(2026, 11, 26, 10), date(2026, 11, 24))
    assert "an appointment on 26/11/2026 at 10:00." in outbox[0].body


def test_changed_by_the_studio_has_the_address(outbox: Outbox) -> None:
    email.send_changed_by_studio_notification(TO, "24/11/2026 10:00", WHEN, "Removal")
    assert settings.studio_address in outbox[0].body
