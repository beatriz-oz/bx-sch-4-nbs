"""Small tools shared by the tests: login headers, reading answers, studio times and the fake mail server."""

import re
from dataclasses import dataclass
from datetime import date, datetime, time
from email.message import EmailMessage
from io import BytesIO
from smtplib import SMTPRecipientsRefused
from typing import Any, Protocol, Self

from httpx2 import Response
from openpyxl import load_workbook
from openpyxl.worksheet.worksheet import Worksheet

from bx_sch_4_nbs.database.models import Appointment, User
from bx_sch_4_nbs.helpers.authentication import create_access_token
from bx_sch_4_nbs.helpers.common import to_utc

type Headers = dict[str, str]


class MakeUser(Protocol):
    """The make_user fixture: saves a client (or any user) and returns it."""

    def __call__(self, name: str = ..., *, email: str | None = ..., phone: str | None = ..., **fields: Any) -> User: ...


class MakeAppointment(Protocol):
    """The make_appointment fixture: saves an appointment straight to the database and returns it."""

    def __call__(self, user: User, scheduled_at: datetime, **fields: Any) -> Appointment: ...


# --- the API ---


def auth(user: User) -> Headers:
    return {"Authorization": f"Bearer {create_access_token(user)}"}


def bearer(response: Response) -> Headers:
    """The login headers from an answer that carries a token."""
    return {"Authorization": f"Bearer {detail_of(response)['access_token']}"}


def detail_of(response: Response, status_code: int = 200) -> Any:
    """The "detail" of an answer, after checking its status code."""
    assert response.status_code == status_code, response.text
    return response.json()["detail"]


def api_time(moment: datetime) -> str:
    """A UTC time from the database, as the site sends it."""
    return f"{moment.isoformat()}Z"


def studio_time(day: date, hour: int, minute: int = 0) -> datetime:
    """A Lisbon wall-clock time, as stored (UTC)."""
    return to_utc(datetime.combine(day, time(hour, minute)))


def first_sheet(response: Response) -> Worksheet:
    sheet = load_workbook(BytesIO(response.content)).active
    assert isinstance(sheet, Worksheet)
    return sheet


# --- emails ---


@dataclass
class SentEmail:
    to: str
    subject: str
    body: str

    @property
    def code(self) -> str:
        """The 6-digit code written in the email."""
        match = re.search(r"\b\d{6}\b", self.body)
        assert match is not None, self.body
        return match.group()


class Outbox(list[SentEmail]):
    """Every email the code under test sent, the oldest first. Nothing leaves the computer."""

    def __init__(self) -> None:
        super().__init__()
        self.refused: set[str] = set()
        self.server_is_down = False

    @property
    def recipients(self) -> list[str]:
        return [message.to for message in self]


class FakeSMTP:
    """Takes the place of smtplib.SMTP: puts the messages in the outbox."""

    def __init__(self, outbox: Outbox) -> None:
        if outbox.server_is_down:
            raise ConnectionRefusedError("The mail server is down.")
        self.outbox = outbox

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        pass

    def starttls(self) -> None:
        pass

    def login(self, *args: object) -> None:
        pass

    def send_message(self, message: EmailMessage) -> None:
        to = message["To"]
        if to in self.outbox.refused:
            raise SMTPRecipientsRefused({to: (550, b"mailbox full")})
        # The email package ends every body with a line break.
        self.outbox.append(SentEmail(to, message["Subject"], message.get_content().removesuffix("\n")))
