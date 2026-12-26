"""Deleting an account (by the client, or after 2 years without appointments) and the 10-year limit of the records."""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from bx_sch_4_nbs.database.models import Appointment, PreApprovedInstagram, RemovalRequest, User, UserProfile
from bx_sch_4_nbs.database.queries.privacy import DELETED_NAME, apply_retention, delete_own_account
from bx_sch_4_nbs.database.types import AppointmentStatus
from tests.helpers import Headers, MakeAppointment, MakeUser, detail_of

URL = "/v1/auth/me"


@pytest.fixture
def completed(ana: User, now: datetime, make_appointment: MakeAppointment) -> Appointment:
    return make_appointment(
        ana,
        now - timedelta(days=40),
        status=AppointmentStatus.COMPLETED,
        final_price=Decimal(40),
        notes="a minha nota",
        completion_notes="nota do estudio",
    )


# --- she deletes her account ---


def test_with_past_appointments_only_her_data_goes(
    client: TestClient, session: Session, ana: User, completed: Appointment, ana_auth: Headers
) -> None:
    ana.studio_notes = "pele sensivel"
    ana.password_hash = "x"
    session.add(PreApprovedInstagram(instagram="ana.test"))
    session.add(UserProfile(user_id=completed.user_id, notes="perfil"))
    session.commit()

    detail_of(client.delete(URL, headers=ana_auth))
    session.expire_all()

    assert ana.name == DELETED_NAME
    assert ana.deleted_at is not None
    assert (ana.instagram, ana.email_hash, ana.phone_hash) == (None, None, None)
    assert (ana.email_encrypted, ana.phone_encrypted) == (None, None)
    assert (ana.password_hash, ana.studio_notes) == (None, None)
    assert (ana.is_active, ana.wants_agenda_emails) == (False, False)
    assert session.exec(select(PreApprovedInstagram)).all() == []
    assert session.exec(select(UserProfile)).all() == []

    # The appointment stays for the studio's accounts, without what was written about her.
    assert completed.final_price == Decimal(40)
    assert (completed.notes, completed.completion_notes) == (None, None)

    # Her old login stops working.
    assert client.get(URL, headers=ana_auth).status_code == 401


def test_without_appointments_the_account_disappears(
    client: TestClient, session: Session, ana: User, ana_auth: Headers
) -> None:
    ana_id = ana.id
    detail_of(client.delete(URL, headers=ana_auth))
    session.expire_all()
    assert session.exec(select(User).where(User.id == ana_id)).first() is None


def test_with_an_appointment_coming_up_it_is_refused(
    client: TestClient, ana: User, now: datetime, make_appointment: MakeAppointment, ana_auth: Headers
) -> None:
    make_appointment(ana, now + timedelta(days=3), status=AppointmentStatus.CONFIRMED)
    assert client.delete(URL, headers=ana_auth).status_code == 409
    assert ana.instagram == "ana.test"


def test_the_studio_cannot_delete_its_own(client: TestClient, admin_auth: Headers) -> None:
    assert client.delete(URL, headers=admin_auth).status_code == 409
    assert client.delete(URL).status_code == 401


@pytest.mark.usefixtures("completed")
def test_removal_requests_go_with_the_account(session: Session, ana: User, now: datetime) -> None:
    session.add(RemovalRequest(user_id=ana.id or 0, created_at=now))
    session.commit()
    delete_own_account(session, ana, now)
    assert session.exec(select(RemovalRequest)).all() == []
    assert ana.deleted_at is not None


# --- the automatic clean-up ---


def years_ago(now: datetime, years: int) -> datetime:
    return now - timedelta(days=years * 365)


def test_retention(session: Session, now: datetime, make_user: MakeUser, make_appointment: MakeAppointment) -> None:
    done = AppointmentStatus.COMPLETED
    old = make_user("Old", created_at=years_ago(now, 4))
    make_appointment(old, years_ago(now, 3), status=done)
    recent = make_user("Recent", created_at=years_ago(now, 4))
    make_appointment(recent, now - timedelta(days=200), status=done)
    busy = make_user("Busy", created_at=years_ago(now, 4))
    make_appointment(busy, now + timedelta(days=3))
    make_user("Idle", created_at=years_ago(now, 3))
    ancient = make_user("Ancient", created_at=years_ago(now, 12))
    make_appointment(ancient, years_ago(now, 11), status=done)

    accounts, records = apply_retention(session, now)
    session.commit()

    assert accounts >= 3
    assert records == 1
    # Idle (never booked) and Ancient (her only record passed the 10 years) are gone.
    assert session.exec(select(User).order_by(col(User.id))).all() == [old, recent, busy]
    assert old.deleted_at is not None
    assert recent.deleted_at is None
    assert busy.deleted_at is None
    assert len(session.exec(select(Appointment)).all()) == 3

    assert apply_retention(session, now) == (0, 0)


def test_retention_spares_a_client_who_has_just_asked_for_a_removal(
    session: Session, now: datetime, make_user: MakeUser
) -> None:
    old = make_user("Old", created_at=years_ago(now, 3))
    session.add(RemovalRequest(user_id=old.id or 0, created_at=now))
    session.commit()
    assert apply_retention(session, now) == (0, 0)
    assert session.exec(select(User)).all() == [old]
