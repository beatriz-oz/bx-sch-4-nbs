"""
Removal requests: a client asks for a removal on the site, without a day or time, and talks to the
studio on Instagram. Once they agree a time, the studio books the removal, which closes the request.

    PENDING -> SCHEDULED (the studio booked a removal for her) or DISMISSED (it will not happen)

A client has one pending request at a time.
"""

from datetime import datetime

from sqlmodel import Session, col, select

from bx_sch_4_nbs.database.exceptions import (
    DuplicateResourceError,
    RemovalRequestNotPendingError,
    ResourceDoesNotExistError,
)
from bx_sch_4_nbs.database.models import Appointment, RemovalRequest, User
from bx_sch_4_nbs.database.types import RemovalRequestStatus, Service


def get_pending_request(session: Session, user_id: int) -> RemovalRequest | None:
    return session.exec(
        select(RemovalRequest).where(
            RemovalRequest.user_id == user_id, RemovalRequest.status == RemovalRequestStatus.PENDING
        )
    ).first()


def create_request(session: Session, user_id: int, notes: str | None, now: datetime) -> RemovalRequest:
    # Locks the client's row: two requests sent at once (a double tap) wait for each other.
    session.exec(select(User.id).where(User.id == user_id).with_for_update()).one()
    if get_pending_request(session, user_id) is not None:
        raise DuplicateResourceError(
            "You already asked for a removal. Send a message to @nailsbyscooby on Instagram to agree the day and time."
        )

    request = RemovalRequest(user_id=user_id, notes=notes, created_at=now)
    session.add(request)
    session.flush()
    return request


def list_pending_requests(session: Session) -> list[tuple[RemovalRequest, User]]:
    """The oldest first: who has been waiting longer comes first."""
    return list(
        session.exec(
            select(RemovalRequest, User)
            .join(User, col(RemovalRequest.user_id) == col(User.id))
            .where(RemovalRequest.status == RemovalRequestStatus.PENDING)
            .order_by(col(RemovalRequest.created_at), col(RemovalRequest.id))
        ).all()
    )


def dismiss_request(session: Session, request_id: int, now: datetime) -> RemovalRequest:
    request = session.get(RemovalRequest, request_id, with_for_update=True)
    if request is None:
        raise ResourceDoesNotExistError(f"Removal request {request_id} does not exist.")
    if request.status != RemovalRequestStatus.PENDING:
        raise RemovalRequestNotPendingError("This removal request was already scheduled or dismissed.")

    request.status = RemovalRequestStatus.DISMISSED
    request.closed_at = now
    session.add(request)
    session.flush()
    return request


def fulfil_pending_request(session: Session, appointment: Appointment, now: datetime) -> None:
    """
    The studio booked something for this client: if it is a removal, it answers her pending request,
    whichever page it was booked from. A removal from before the request (added to the history) does not.
    """
    if appointment.service != Service.REMOVAL:
        return
    request = get_pending_request(session, appointment.user_id)
    if request is None or appointment.scheduled_at < request.created_at:
        return

    request.status = RemovalRequestStatus.SCHEDULED
    request.appointment_id = appointment.id
    request.closed_at = now
    session.add(request)
    session.flush()
