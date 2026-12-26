"""
The fixtures of every test.

The tests use their own database (the name in DATABASE_URL + "_test"), created from the migrations when
pytest starts: the development data is never read or changed. Each test runs inside a transaction that is
rolled back at the end, so no test sees what another one did. Emails go to the outbox, never to a server.
"""

from collections.abc import Iterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import count
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, make_url, text
from sqlmodel import Session, create_engine

from alembic import command
from bx_sch_4_nbs.config import settings
from bx_sch_4_nbs.database.helpers import get_session
from bx_sch_4_nbs.database.models import Appointment, BookedSlot, Policy, PublishedMonth, User
from bx_sch_4_nbs.database.types import AppointmentStatus, NailArtLevel, NailSize, Service, UserRole
from bx_sch_4_nbs.helpers import email as email_helper
from bx_sch_4_nbs.helpers.common import to_studio_time, utc_now
from bx_sch_4_nbs.helpers.security import encrypt_email, encrypt_phone, hash_email, hash_password, hash_phone
from bx_sch_4_nbs.main import app
from tests.helpers import FakeSMTP, Headers, MakeAppointment, MakeUser, Outbox, auth

ROOT = Path(__file__).parent.parent
SIZED_SERVICES = (Service.APPLICATION, Service.MAINTENANCE)

# --- the database ---


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    """A new, empty test database, with every migration applied (they also insert the prices)."""
    url = make_url(settings.database_url)
    name = f"{url.database}_test"
    test_url = url.set(database=name)

    server = create_engine(url.set(database=None), isolation_level="AUTOCOMMIT")
    with server.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS `{name}`"))
        connection.execute(text(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4"))
    server.dispose()

    migrations = Config()
    migrations.set_main_option("script_location", str(ROOT / "alembic"))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(settings, "database_url", test_url.render_as_string(hide_password=False))
        command.upgrade(migrations, "head")

    engine = create_engine(test_url, connect_args={"init_command": "SET time_zone = '+00:00'"})
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    """
    The session of the test, shared with the API. A commit only reaches a savepoint: the outer
    transaction is rolled back at the end. An error answer (e.g. 409) rolls back what was not
    committed yet, so what a test prepares must be committed (make_user and make_appointment do it).
    """
    with engine.connect() as connection:
        transaction = connection.begin()
        with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
            yield session
        transaction.rollback()


@pytest.fixture
def client(session: Session) -> Iterator[TestClient]:
    """The API, working on the session of the test."""

    def override_session() -> Iterator[Session]:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise

    app.dependency_overrides[get_session] = override_session
    yield TestClient(app)
    app.dependency_overrides.clear()


# --- emails ---


@pytest.fixture(autouse=True)
def outbox(monkeypatch: pytest.MonkeyPatch) -> Outbox:
    """The emails sent during the test. For every test, so none can ever reach a real server."""
    outbox = Outbox()
    monkeypatch.setattr(email_helper.smtplib, "SMTP", lambda *args, **kwargs: FakeSMTP(outbox))
    return outbox


# --- what most tests need in the database ---


@pytest.fixture
def now() -> datetime:
    return utc_now()


@pytest.fixture
def policy(session: Session) -> Policy:
    policy = Policy(version="test-1", content="Booking policies used by the tests.")
    session.add(policy)
    session.commit()
    return policy


@pytest.fixture
def make_user(session: Session) -> MakeUser:
    """A client, by default registered, approved and with her email verified."""
    numbers = count(1)

    def make(
        name: str = "Ana",
        *,
        email: str | None = None,
        phone: str | None = None,
        password: str | None = None,
        **fields: Any,
    ) -> User:
        email = email or f"{name.lower()}@studio-tests.pt"
        phone = phone or f"+35191{3000000 + next(numbers)}"
        values: dict[str, Any] = {
            "last_name": "Test",
            "instagram": f"{name.lower()}.test",
            "is_active": True,
            "email_verified": True,
            "approved_at": datetime(2026, 1, 1),
            "password_hash": hash_password(password) if password else None,
            **fields,
        }
        user = User(
            name=name,
            email_encrypted=encrypt_email(email),
            email_hash=hash_email(email),
            phone_encrypted=encrypt_phone(phone),
            phone_hash=hash_phone(phone),
            **values,
        )
        session.add(user)
        session.commit()
        return user

    return make


@pytest.fixture
def make_appointment(session: Session, policy: Policy) -> MakeAppointment:
    """An appointment (by default a removal waiting for the deposit), with its time booked unless cancelled."""

    def make(user: User, scheduled_at: datetime, **fields: Any) -> Appointment:
        service = fields.get("service", Service.REMOVAL)
        sized = {"nail_size": NailSize.MEDIUM, "nail_art_level": NailArtLevel.LEVEL_1}
        values: dict[str, Any] = {
            "status": AppointmentStatus.SCHEDULED,
            "service": service,
            "estimated_price": Decimal(40),
            **(sized if service in SIZED_SERVICES else {}),
            **fields,
        }
        assert user.id is not None
        assert policy.id is not None
        appointment = Appointment(user_id=user.id, scheduled_at=scheduled_at, policy_id=policy.id, **values)
        session.add(appointment)
        session.flush()
        if appointment.status != AppointmentStatus.CANCELLED:
            assert appointment.id is not None
            session.add(BookedSlot(slot_at=scheduled_at, appointment_id=appointment.id))
        session.commit()
        return appointment

    return make


@pytest.fixture
def admin(make_user: MakeUser) -> User:
    return make_user("Scooby", role=UserRole.SUPER_ADMIN, instagram=None)


@pytest.fixture
def admin_auth(admin: User) -> Headers:
    return auth(admin)


@pytest.fixture
def ana(make_user: MakeUser) -> User:
    """A registered client."""
    return make_user("Ana")


@pytest.fixture
def ana_auth(ana: User) -> Headers:
    return auth(ana)


@pytest.fixture
def open_days(session: Session, now: datetime) -> list[date]:
    """The days open by default (Tuesday to Friday) of a published month, about two months from now."""
    first = (to_studio_time(now).date().replace(day=1) + timedelta(days=62)).replace(day=1)
    session.add(PublishedMonth(year=first.year, month=first.month))
    session.commit()
    days = [first + timedelta(days=number) for number in range(28)]
    return [day for day in days if day.weekday() in settings.open_weekdays]
