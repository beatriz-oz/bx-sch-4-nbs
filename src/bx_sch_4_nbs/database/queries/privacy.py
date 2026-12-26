"""
Personal data (GDPR): deleting an account, and keeping data only as long as the privacy policy says.

    - A client can delete her account (right to erasure): her personal data is removed at once.
    - An account without appointments for 2 years is deleted the same way.
    - Appointment records (dates, services, prices) stay 10 years, the period the Portuguese tax law asks
      for the accounts, but without anything that says who the client was. Then they are deleted too.

"Deleting" an account with past appointments anonymises it: the row stays (the appointments point to it)
with no name, contact, Instagram, password or notes. The reports keep their totals.
"""

from datetime import datetime, timedelta

from sqlmodel import Session, col, delete, func, select

from bx_sch_4_nbs.database.exceptions import ResourceInUseError
from bx_sch_4_nbs.database.models import (
    Appointment,
    BookedSlot,
    PreApprovedInstagram,
    RemovalRequest,
    User,
    UserProfile,
    VerificationCode,
)
from bx_sch_4_nbs.database.queries.removal_requests import get_pending_request
from bx_sch_4_nbs.database.types import AppointmentStatus, UserRole

# The privacy policy promises these periods: change both together.
INACTIVE_ACCOUNT_YEARS = 2
APPOINTMENT_RECORDS_YEARS = 10

# What a deleted client is called in the studio's history and reports.
DELETED_NAME = "—"

UPCOMING_STATUSES = (AppointmentStatus.SCHEDULED, AppointmentStatus.CONFIRMED)


def years_before(moment: datetime, years: int) -> datetime:
    """The same day `years` years earlier (29 February becomes 28 February)."""
    try:
        return moment.replace(year=moment.year - years)
    except ValueError:
        return moment.replace(year=moment.year - years, day=28)


def has_upcoming_appointments(session: Session, user: User, now: datetime) -> bool:
    return (
        session.exec(
            select(Appointment.id).where(
                Appointment.user_id == user.id,
                col(Appointment.status).in_(UPCOMING_STATUSES),
                col(Appointment.scheduled_at) >= now - timedelta(hours=12),
            )
        ).first()
        is not None
    )


def delete_own_account(session: Session, user: User, now: datetime) -> None:
    """
    A client deletes her account. Refused while she has an appointment coming (or today's): it has a deposit
    and a slot, so she cancels it first, under the booking policies, or talks to the studio.
    """
    if user.role != UserRole.USER:
        raise ResourceInUseError("The studio's account cannot be deleted here.")
    if has_upcoming_appointments(session, user, now):
        raise ResourceInUseError("You have an appointment coming up: cancel it first, then delete your account.")
    erase_client(session, user, now)


def erase_client(session: Session, user: User, now: datetime) -> None:
    """
    Removes everything that identifies the client. Without appointments, the account goes entirely;
    with them, it stays as an anonymous row the appointments still point to (for the accounts).
    """
    assert user.id is not None
    if user.instagram:
        session.exec(delete(PreApprovedInstagram).where(col(PreApprovedInstagram.instagram) == user.instagram))
    session.exec(delete(UserProfile).where(col(UserProfile.user_id) == user.id))
    session.exec(delete(VerificationCode).where(col(VerificationCode.user_id) == user.id))
    session.exec(delete(RemovalRequest).where(col(RemovalRequest.user_id) == user.id))

    appointments = session.exec(select(Appointment).where(Appointment.user_id == user.id)).all()
    if not appointments:
        session.delete(user)
        session.flush()
        return

    # Free text may say who she is (or something about her health): it goes. Dates, services and prices stay.
    for appointment in appointments:
        appointment.notes = None
        appointment.completion_notes = None
        session.add(appointment)

    user.name = DELETED_NAME
    user.last_name = ""
    user.instagram = None
    user.email_encrypted = None
    user.email_hash = None
    user.phone_encrypted = None
    user.phone_hash = None
    user.password_hash = None
    user.is_active = False
    user.email_verified = False
    user.wants_agenda_emails = False
    user.studio_notes = None
    user.approved_at = None
    user.deleted_at = now
    # Every session she had open stops working (see get_current_user).
    user.password_changed_at = now
    session.add(user)
    session.flush()


def apply_retention(session: Session, now: datetime) -> tuple[int, int]:
    """
    Run once a day by the scheduler. Returns (accounts deleted, appointment records deleted).

    1. Clients whose last appointment (or, without any, the account's creation) was over 2 years ago,
       and who have nothing coming up nor a removal request waiting, are erased.
    2. Appointments over 10 years old are deleted; an anonymous account left without any goes too.
    """
    inactive_since = years_before(now, INACTIVE_ACCOUNT_YEARS)
    last_appointment = (
        select(Appointment.user_id, func.max(Appointment.scheduled_at).label("last_at"))
        .group_by(col(Appointment.user_id))
        .subquery()
    )
    candidates = session.exec(
        select(User, last_appointment.c.last_at)
        .outerjoin(last_appointment, last_appointment.c.user_id == User.id)
        .where(User.role == UserRole.USER, col(User.deleted_at).is_(None))
    ).all()
    accounts = 0
    for user, last_at in candidates:
        last_seen = last_at or user.created_at
        if last_seen is None or last_seen >= inactive_since or user.id is None:
            continue
        # A former client who has just asked for a removal is back: she has no appointment yet.
        is_back = has_upcoming_appointments(session, user, now) or get_pending_request(session, user.id) is not None
        if not is_back:
            erase_client(session, user, now)
            accounts += 1

    too_old = years_before(now, APPOINTMENT_RECORDS_YEARS)
    old_ids = list(session.exec(select(Appointment.id).where(col(Appointment.scheduled_at) < too_old)).all())
    if old_ids:
        session.exec(delete(BookedSlot).where(col(BookedSlot.appointment_id).in_(old_ids)))
        session.exec(delete(Appointment).where(col(Appointment.id).in_(old_ids)))
        # Anonymous accounts that no longer have any appointment: nothing left to keep.
        still_used = select(Appointment.user_id).distinct()
        session.exec(
            delete(User).where(
                col(User.deleted_at).is_not(None),
                col(User.id).not_in(still_used),
            )
        )
    session.flush()
    return accounts, len(old_ids)
