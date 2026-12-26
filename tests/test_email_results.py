"""Sending never breaks the request: it says which emails failed."""

from datetime import date, datetime

from bx_sch_4_nbs.helpers import email
from tests.helpers import Outbox

FULL = "full@studio-tests.pt"
ADDRESSES = ["a@studio-tests.pt", FULL, "b@studio-tests.pt"]


def send_reminder(to: str) -> bool:
    return email.send_attendance_reminder(to, datetime(2026, 10, 15, 10), date(2026, 10, 14))


def send_to_all() -> set[str]:
    return email.send_emails([email._build_message(to, "subject", "body") for to in ADDRESSES])


def test_sent() -> None:
    assert send_reminder("a@studio-tests.pt") is True


def test_a_full_mailbox_does_not_stop_the_others(outbox: Outbox) -> None:
    outbox.refused = {FULL}
    assert send_reminder(FULL) is False
    assert send_to_all() == {FULL}
    assert outbox.recipients == ["a@studio-tests.pt", "b@studio-tests.pt"]


def test_server_down_means_all_failed(outbox: Outbox) -> None:
    outbox.server_is_down = True
    assert send_reminder("a@studio-tests.pt") is False
    assert send_to_all() == set(ADDRESSES)
