from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import and_, case, func, or_
from sqlmodel import Session, col, select

from bx_sch_4_nbs.config import settings
from bx_sch_4_nbs.database.exceptions import (
    AppointmentChangeNotAllowedError,
    AppointmentNotActiveError,
    AppointmentTooEarlyError,
    CancellationNotAllowedError,
    ResourceDoesNotExistError,
    ResourceInUseError,
)
from bx_sch_4_nbs.database.models import Appointment, PreApprovedInstagram, User
from bx_sch_4_nbs.database.queries import approved_list, changes, prices, removal_requests, schedule, users
from bx_sch_4_nbs.database.types import (
    NAIL_DETAIL_SERVICES,
    STUDIO_ONLY_SERVICES,
    AppointmentStatus,
    CancellationReason,
    NailArtLevel,
    NailSize,
    Service,
    TradeItem,
    UserRole,
)
from bx_sch_4_nbs.helpers.security import hash_email, hash_phone, normalize_phone


def confirm_deposit(session: Session, appointment_id: int, now: datetime) -> tuple[Appointment, User, bool]:
    appointment = session.get(Appointment, appointment_id)

    if not appointment:
        raise ResourceDoesNotExistError("The appointment does not exist")

    user = session.get(User, appointment.user_id)
    if not user:
        raise ResourceDoesNotExistError("The user does not exist")

    if appointment.status not in schedule.ACTIVE_STATUSES:
        raise AppointmentNotActiveError(
            f"Appointment cannot be confirmed, the current status is: {appointment.status.value}"
        )

    if appointment.deposit_paid_at is not None:
        return appointment, user, False

    appointment.status = AppointmentStatus.CONFIRMED
    appointment.deposit_paid_at = now
    session.add(appointment)
    session.flush()

    return appointment, user, True


def cancel_appointment_by_studio(
    session: Session,
    appointment_id: int,
    admin_id: int,
    now: datetime,
) -> tuple[Appointment, User]:
    appointment = session.get(Appointment, appointment_id)

    if not appointment:
        raise ResourceDoesNotExistError("The appointment does not exist")

    user = session.get(User, appointment.user_id)
    if not user:
        raise ResourceDoesNotExistError("The user does not exist")

    if appointment.status not in schedule.ACTIVE_STATUSES:
        raise AppointmentNotActiveError(
            f"Appointment cannot be cancelled, the current status is: {appointment.status.value}"
        )

    if appointment.scheduled_at <= now:
        raise CancellationNotAllowedError(
            "This appointment cannot be cancelled. Please, define this appointment as completed or no_show"
        )

    schedule.apply_cancellation(
        session,
        appointment,
        reason=CancellationReason.BY_STUDIO,
        cancelled_by=admin_id,
        now=now,
    )

    return appointment, user


def _get_appointment_to_finish(session: Session, appointment_id: int, now: datetime) -> tuple[Appointment, User]:
    appointment = session.get(Appointment, appointment_id)

    if not appointment:
        raise ResourceDoesNotExistError("The appointment does not exist")

    user = session.get(User, appointment.user_id)
    if not user:
        raise ResourceDoesNotExistError("The user does not exist")

    if appointment.status not in schedule.ACTIVE_STATUSES:
        raise AppointmentNotActiveError(
            f"Appointment cannot be finished, the current status is: {appointment.status.value}"
        )

    if appointment.scheduled_at > now:
        raise AppointmentTooEarlyError("This appointment has not started yet, so it cannot be finished")

    return appointment, user


def complete_appointment(
    session: Session,
    appointment_id: int,
    final_price: Decimal,
    duration_minutes: int | None,
    completion_notes: str | None,
    now: datetime,
    approve_client: bool = False,
    *,
    nail_art_level: NailArtLevel | None = None,
    broken_nails: int | None = None,
    extra_charms: int = 0,
    has_other_professional_nails: bool | None = None,
) -> tuple[Appointment, User]:
    """What was really done is saved with the price. Details left out (None) stay as they were booked."""
    appointment, user = _get_appointment_to_finish(session, appointment_id, now)
    if appointment.service == Service.TRADING and final_price != 0:
        raise AppointmentChangeNotAllowedError("A trade has no price: complete it with 0.")
    if appointment.service not in NAIL_DETAIL_SERVICES and (nail_art_level or broken_nails or extra_charms):
        raise AppointmentChangeNotAllowedError(
            f"{appointment.service.value} does not take nail art level, broken nails or extra charms."
        )

    if nail_art_level is not None:
        appointment.nail_art_level = nail_art_level
    if broken_nails is not None:
        appointment.broken_nails = broken_nails
    if has_other_professional_nails is not None:
        appointment.has_other_professional_nails = has_other_professional_nails
    appointment.extra_charms = extra_charms

    if approve_client and user.approved_at is None:
        user.approved_at = now
        session.add(user)

    appointment.status = AppointmentStatus.COMPLETED
    appointment.final_price = final_price
    # Not recorded: keep what was there (the planned duration of a trade).
    if duration_minutes is not None:
        appointment.duration_minutes = duration_minutes
    appointment.completion_notes = completion_notes
    session.add(appointment)
    session.flush()

    return appointment, user


def mark_no_show(session: Session, appointment_id: int, now: datetime) -> tuple[Appointment, User]:
    appointment, user = _get_appointment_to_finish(session, appointment_id, now)

    appointment.status = AppointmentStatus.NO_SHOW
    session.add(appointment)
    session.flush()

    return appointment, user


def estimate_final_price(
    session: Session,
    appointment_id: int,
    *,
    service: Service | None,
    nail_size: NailSize | None,
    nail_art_level: NailArtLevel | None,
    broken_nails: int | None,
    extra_charms: int,
    complete_removal: bool,
) -> tuple[Service, Decimal]:
    appointment = session.get(Appointment, appointment_id)

    if not appointment:
        raise ResourceDoesNotExistError("The appointment does not exist")

    # What was not changed in the form keeps the value chosen when booking.
    service = service or appointment.service
    nail_size = nail_size or appointment.nail_size
    nail_art_level = nail_art_level or appointment.nail_art_level

    if service in STUDIO_ONLY_SERVICES:
        return service, appointment.estimated_price
    if service in NAIL_DETAIL_SERVICES and (nail_size is None or nail_art_level is None):
        raise AppointmentChangeNotAllowedError("Choose the nail size and the nail art level to calculate the price.")

    price = prices.calculate_price(
        session,
        service=service,
        nail_size=nail_size,
        nail_art_level=nail_art_level,
        broken_nails=appointment.broken_nails if broken_nails is None else broken_nails,
        extra_charms=extra_charms,
        complete_removal=complete_removal,
    )

    return service, price


def get_client(session: Session, user_id: int) -> User:
    user = session.get(User, user_id)
    if user is None or user.role != UserRole.USER:
        raise ResourceDoesNotExistError("The client does not exist")
    return user


def is_within_reminder_window(scheduled_at: datetime, now: datetime) -> bool:
    # Also true for the past: those bookings get no reminder and no welcome email.
    return scheduled_at <= now + timedelta(hours=settings.reminder_hours_before)


def book_appointment_by_studio(
    session: Session,
    *,
    user_id: int,
    scheduled_at: datetime,
    service: Service,
    nail_size: NailSize | None,
    nail_art_level: NailArtLevel | None,
    broken_nails: int,
    has_other_professional_nails: bool,
    estimated_price: Decimal,
    notes: str | None,
    policy_id: int,
    now: datetime,
    trade_item: TradeItem | None = None,
    duration_minutes: int | None = None,
    deposit_paid: bool = False,
) -> Appointment:
    # A squeeze-in was just agreed with the client, so attendance is already confirmed.
    is_squeeze_in = now < scheduled_at and is_within_reminder_window(scheduled_at, now)

    appointment = schedule.create_appointment(
        session,
        user_id=user_id,
        scheduled_at=scheduled_at,
        service=service,
        nail_size=nail_size,
        nail_art_level=nail_art_level,
        broken_nails=broken_nails,
        has_other_professional_nails=has_other_professional_nails,
        estimated_price=estimated_price,
        policy_id=policy_id,
        policies_accepted_at=None,
        notes=notes,
        attendance_confirmed_at=now if is_squeeze_in else None,
        trade_item=trade_item,
        duration_minutes=duration_minutes,
    )

    # Booked with the deposit already paid: the same state as confirming it later (confirm_deposit).
    if deposit_paid:
        appointment.status = AppointmentStatus.CONFIRMED
        appointment.deposit_paid_at = now
        session.add(appointment)
        session.flush()

    removal_requests.fulfil_pending_request(session, appointment, now)
    return appointment


def change_appointment_by_studio(
    session: Session,
    appointment_id: int,
    *,
    scheduled_at: datetime,
    service: Service,
    nail_size: NailSize | None,
    nail_art_level: NailArtLevel | None,
    broken_nails: int,
    has_other_professional_nails: bool,
    estimated_price: Decimal,
    notes: str | None,
    now: datetime,
    trade_item: TradeItem | None = None,
    duration_minutes: int | None = None,
) -> changes.ChangedAppointment:
    """The studio changes anything, at any time. The price is the one she sets."""
    appointment = changes.get_active_appointment(session, appointment_id)
    previous = appointment.scheduled_at

    # Moved into the next hours: agreed with the client just now, as a squeeze-in.
    is_squeeze_in = now < scheduled_at and is_within_reminder_window(scheduled_at, now)
    changes.move_appointment(session, appointment, scheduled_at, attendance_confirmed_at=now if is_squeeze_in else None)

    appointment.service = service
    appointment.nail_size = nail_size
    appointment.nail_art_level = nail_art_level
    appointment.broken_nails = broken_nails
    appointment.has_other_professional_nails = has_other_professional_nails
    appointment.estimated_price = estimated_price
    appointment.notes = notes
    appointment.trade_item = trade_item
    # Still active, so no duration was recorded yet: only a trade has one (planned).
    appointment.duration_minutes = duration_minutes
    session.add(appointment)
    session.flush()
    return changes.ChangedAppointment(appointment, previous)


def edit_completed_appointment(
    session: Session,
    appointment_id: int,
    *,
    scheduled_at: datetime,
    service: Service,
    nail_size: NailSize | None,
    nail_art_level: NailArtLevel | None,
    broken_nails: int,
    extra_charms: int,
    has_other_professional_nails: bool,
    trade_item: TradeItem | None,
    notes: str | None,
    final_price: Decimal,
    duration_minutes: int,
    completion_notes: str | None,
) -> Appointment:
    """
    Fixes what was recorded for an appointment already done (e.g. booked as maintenance, but it was
    an application). No email: the client is not told. The estimated price stays as it was booked.
    """
    appointment = session.get(Appointment, appointment_id)
    if appointment is None:
        raise ResourceDoesNotExistError(f"Appointment {appointment_id} does not exist.")
    if appointment.status != AppointmentStatus.COMPLETED:
        raise AppointmentNotActiveError("Only completed appointments can be fixed here.")

    if scheduled_at != appointment.scheduled_at:
        # Moves its booked slot too (it keeps the time taken), but nothing starts again: it is done.
        reminder_sent_at = appointment.reminder_sent_at
        changes.move_appointment(session, appointment, scheduled_at, appointment.attendance_confirmed_at)
        appointment.reminder_sent_at = reminder_sent_at

    appointment.service = service
    appointment.nail_size = nail_size
    appointment.nail_art_level = nail_art_level
    appointment.broken_nails = broken_nails
    appointment.extra_charms = extra_charms
    appointment.has_other_professional_nails = has_other_professional_nails
    appointment.trade_item = trade_item
    appointment.notes = notes
    appointment.final_price = final_price
    appointment.duration_minutes = duration_minutes
    appointment.completion_notes = completion_notes
    session.add(appointment)
    session.flush()
    return appointment


def search_clients(session: Session, search: str, limit: int) -> list[User]:
    term = search.strip().lstrip("@")
    conditions = [
        col(User.name).contains(term),
        col(User.last_name).contains(term),
        col(User.instagram).contains(term.lower()),
        col(User.email_hash) == hash_email(term),
    ]
    # Phone and email are encrypted, so they can only be found by their exact hash.
    try:
        conditions.append(col(User.phone_hash) == hash_phone(normalize_phone(term)))
    except ValueError:
        pass

    return list(
        session.exec(
            select(User)
            .where(User.role == UserRole.USER, or_(*conditions))
            .order_by(col(User.name), col(User.last_name))
            .limit(limit)
        ).all()
    )


# --- payments: pending deposits, refunds, cancellations ---

RECENT_CANCELLATIONS_DAYS = 30


def mark_deposit_refunded(session: Session, appointment_id: int, now: datetime) -> tuple[Appointment, User]:
    appointment = session.get(Appointment, appointment_id)
    if not appointment:
        raise ResourceDoesNotExistError("The appointment does not exist")

    user = session.get(User, appointment.user_id)
    if not user:
        raise ResourceDoesNotExistError("The user does not exist")

    # Already marked: nothing to do (a double click must not change the date).
    if appointment.deposit_refunded_at is not None:
        return appointment, user

    if not schedule.is_refund_due(appointment):
        raise AppointmentNotActiveError("No refund is due for this appointment.")

    appointment.deposit_refunded_at = now
    session.add(appointment)
    session.flush()
    return appointment, user


def set_late_cancellation_refund(session: Session, appointment_id: int, allowed: bool) -> tuple[Appointment, User]:
    """
    The client told the studio she cannot come: she can then cancel on the site, even less than
    48h before, and get the deposit back. Only while the appointment is still to come.
    """
    appointment = session.get(Appointment, appointment_id)
    if not appointment:
        raise ResourceDoesNotExistError("The appointment does not exist")

    user = session.get(User, appointment.user_id)
    if not user:
        raise ResourceDoesNotExistError("The user does not exist")

    if appointment.status not in schedule.ACTIVE_STATUSES:
        raise AppointmentNotActiveError(
            f"Only upcoming appointments can change this, the current status is: {appointment.status.value}"
        )

    appointment.late_cancellation_refund = allowed
    session.add(appointment)
    session.flush()
    return appointment, user


def pending_deposits(session: Session, now: datetime) -> list[tuple[Appointment, User]]:
    """Upcoming appointments still waiting for the deposit (studio-only services never need one)."""
    return list(
        session.exec(
            select(Appointment, User)
            .join(User, col(Appointment.user_id) == col(User.id))
            .where(
                Appointment.status == AppointmentStatus.SCHEDULED,
                col(Appointment.service).not_in(STUDIO_ONLY_SERVICES),
                col(Appointment.scheduled_at) > now,
            )
            .order_by(col(Appointment.scheduled_at))
        ).all()
    )


def refunds_due(session: Session) -> list[tuple[Appointment, User]]:
    """Cancelled appointments whose paid deposit must still be given back, the oldest first."""
    return list(
        session.exec(
            select(Appointment, User)
            .join(User, col(Appointment.user_id) == col(User.id))
            .where(
                Appointment.status == AppointmentStatus.CANCELLED,
                col(Appointment.deposit_paid_at).is_not(None),
                # The same rule as schedule.gives_deposit_back, in SQL.
                or_(
                    col(Appointment.cancellation_reason).in_(schedule.REFUNDABLE_REASONS),
                    and_(
                        col(Appointment.cancellation_reason) == CancellationReason.CLIENT_LATE,
                        col(Appointment.late_cancellation_refund).is_(True),
                    ),
                ),
                col(Appointment.deposit_refunded_at).is_(None),
            )
            .order_by(col(Appointment.cancelled_at))
        ).all()
    )


def recent_cancellations(session: Session, now: datetime) -> list[tuple[Appointment, User]]:
    since = now - timedelta(days=RECENT_CANCELLATIONS_DAYS)
    return list(
        session.exec(
            select(Appointment, User)
            .join(User, col(Appointment.user_id) == col(User.id))
            .where(Appointment.status == AppointmentStatus.CANCELLED, col(Appointment.cancelled_at) >= since)
            .order_by(col(Appointment.cancelled_at).desc())
        ).all()
    )


# --- clients ---


def clients_overview(
    session: Session, *, registered: bool, now: datetime
) -> list[tuple[User, int, datetime | None, datetime | None, int]]:
    """
    The clients with password (registered) or without (pending), each with the number of
    completed visits, the last visit, the next appointment and how many appointments she ever had
    (any status). One query with LEFT JOIN, so clients who never booked are listed too.
    """
    completed = col(Appointment.status) == AppointmentStatus.COMPLETED
    upcoming = col(Appointment.status).in_(schedule.ACTIVE_STATUSES) & (col(Appointment.scheduled_at) > now)

    rows = session.exec(
        select(
            User,
            func.count(case((completed, col(Appointment.id)))),
            func.max(case((completed, col(Appointment.scheduled_at)))),
            func.min(case((upcoming, col(Appointment.scheduled_at)))),
        )
        .join(Appointment, col(Appointment.user_id) == col(User.id), isouter=True)
        .where(col(User.role) == UserRole.USER, col(User.is_active).is_(registered))
        .group_by(col(User.id))
        .order_by(col(User.name), col(User.last_name))
    ).all()
    # Every appointment, any status (a second query: select() types at most 4 columns).
    totals = dict(
        session.exec(
            select(Appointment.user_id, func.count(col(Appointment.id))).group_by(col(Appointment.user_id))
        ).all()
    )
    return [(user, visits, last, upcoming_at, totals.get(user.id, 0)) for user, visits, last, upcoming_at in rows]


def delete_pending_client(session: Session, user_id: int) -> None:
    """Deletes a pending client (no password) who never had an appointment, e.g. one added by mistake.
    One with appointments stays: they are part of the history and of the reports."""
    user = get_client(session, user_id)
    if user.is_active:
        raise ResourceInUseError("Only pending clients (without a password) can be deleted.")
    has_appointments = session.exec(select(Appointment.id).where(Appointment.user_id == user_id).limit(1)).first()
    if has_appointments is not None:
        raise ResourceInUseError(
            "This client has appointments (past, upcoming or cancelled): she stays, as part of the history."
        )
    session.delete(user)
    session.flush()


def change_pre_approved_instagram(
    session: Session, entry_id: int, instagram: str
) -> tuple[PreApprovedInstagram, User | None]:
    """Fixes a pre-approved handle. The account created with it (a regular client), if any, follows."""
    entry = session.get(PreApprovedInstagram, entry_id)
    if entry is None:
        raise ResourceDoesNotExistError(f"Pre-approved Instagram {entry_id} does not exist.")
    client = users.get_user_by_instagram(session, entry.instagram)
    if instagram != entry.instagram:
        approved_list.rename(session, entry, instagram)
        if client is not None and client.role == UserRole.USER:
            users.set_instagram(session, client, instagram)
    return entry, client if client is not None and client.role == UserRole.USER else None


def change_client_instagram(session: Session, user_id: int, instagram: str) -> User:
    """The studio fixes a client's handle. Her entry in the pre-approved list, if any, follows."""
    user = get_client(session, user_id)
    previous = user.instagram
    if instagram == previous:
        return user
    entry = approved_list.get_by_instagram(session, previous) if previous else None
    users.set_instagram(session, user, instagram)
    if entry is not None and approved_list.get_by_instagram(session, instagram) is None:
        approved_list.rename(session, entry, instagram)
    return user


def set_client_approval(session: Session, user_id: int, approved: bool, now: datetime) -> User:
    """Allows (or no longer allows) a client to come back, i.e. to create a password."""
    user = get_client(session, user_id)
    if approved and user.approved_at is None:
        user.approved_at = now
    elif not approved:
        user.approved_at = None
    session.add(user)
    session.flush()
    return user


def set_client_notes(session: Session, user_id: int, notes: str | None) -> User:
    """The studio's private notes about a client. Blank text clears them."""
    user = get_client(session, user_id)
    user.studio_notes = (notes or "").strip() or None
    session.add(user)
    session.flush()
    return user


def client_appointments(session: Session, user_id: int) -> list[Appointment]:
    """All her appointments, the most recent first."""
    return list(
        session.exec(
            select(Appointment).where(Appointment.user_id == user_id).order_by(col(Appointment.scheduled_at).desc())
        ).all()
    )
