import calendar
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status

from bx_sch_4_nbs.config import settings
from bx_sch_4_nbs.database.helpers import DatabaseSession
from bx_sch_4_nbs.database.models import Appointment, BookedSlot, User
from bx_sch_4_nbs.database.queries import (
    admin,
    availability,
    day_slots,
    expenses,
    policies,
    prices,
    published_months,
    removal_requests,
    reports,
    schedule,
    users,
)
from bx_sch_4_nbs.database.queries import approved_list as queries
from bx_sch_4_nbs.database.queries.admin import cancel_appointment_by_studio
from bx_sch_4_nbs.database.queries.schedule import is_deposit_required, list_appointments
from bx_sch_4_nbs.database.types import AppointmentStatus, NailSize
from bx_sch_4_nbs.helpers import export
from bx_sch_4_nbs.helpers.authentication import CurrentAdmin, get_current_admin
from bx_sch_4_nbs.helpers.common import to_studio_time, utc_now
from bx_sch_4_nbs.helpers.email import (
    booking_details,
    send_agenda_published,
    send_booked_by_studio_notification,
    send_cancelled_by_studio_notification,
    send_changed_by_studio_notification,
    send_deposit_confirmation,
)
from bx_sch_4_nbs.helpers.security import email_or_none, phone_or_none
from bx_sch_4_nbs.routers.schemas.admin import (
    AdminAppointmentResult,
    AdminPayments,
    AppointmentCompletion,
    CategoryExpenses,
    ClientApproval,
    ClientNotes,
    ClientOverview,
    ClientProfile,
    ClientResult,
    CompletedAppointmentDetails,
    ExpenseResult,
    ExpenseSet,
    FinalPriceDetails,
    FinalPriceEstimate,
    InstagramChange,
    LateCancellationRefund,
    MonthReportResult,
    NewPolicy,
    NewPreApprovedInstagram,
    PeriodSummary,
    PolicyResult,
    PreApprovedInstagramResult,
    ServiceReport,
    StudioAppointment,
    StudioAppointmentDetails,
    StudioCancellation,
    TradeReport,
    YearReport,
    YearTotals,
)
from bx_sch_4_nbs.routers.schemas.appointments import AvailabilityPreview, AvailableDay
from bx_sch_4_nbs.routers.schemas.prices import (
    AddonPriceResult,
    AddonPriceUpdate,
    NailArtPriceResult,
    NailArtPriceUpdate,
    ServicePriceResult,
    ServicePriceUpdate,
)
from bx_sch_4_nbs.routers.schemas.removal_requests import AdminRemovalRequestResult
from bx_sch_4_nbs.routers.schemas.responses import (
    AddonPriceResponse,
    AdminAppointmentListResponse,
    AdminAppointmentResponse,
    AdminPaymentsResponse,
    AdminRemovalRequestListResponse,
    AgendaMonthResponse,
    AvailabilityPreviewResponse,
    ClientListResponse,
    ClientOverviewListResponse,
    ClientProfileResponse,
    DaySlotsResponse,
    ExpenseListResponse,
    ExpenseResponse,
    FinalPriceEstimateResponse,
    MessageResponse,
    MonthNotifiedResponse,
    MonthPublishedResponse,
    NailArtPriceResponse,
    PolicyResponse,
    PreApprovedInstagramListResponse,
    PreApprovedInstagramResponse,
    PublishedMonthListResponse,
    ScheduleExceptionListResponse,
    ScheduleExceptionResponse,
    ServicePriceResponse,
    YearReportResponse,
)
from bx_sch_4_nbs.routers.schemas.schedule import (
    AgendaDay,
    AgendaMonth,
    AgendaSlotResult,
    DaySlotsSet,
    MonthNotified,
    MonthPublish,
    PublishedMonthResult,
    ScheduleExceptionResult,
    ScheduleExceptionSet,
)

router = APIRouter(prefix="/admin", tags=["Admin"], dependencies=[Depends(get_current_admin)])


@router.get(
    "/pre-approved-instagrams",
    description="List all pre-approved Instagram handles",
)
def get_pre_approved_instagrams(
    session: DatabaseSession,
) -> PreApprovedInstagramListResponse:
    entries = queries.list_pre_approved_instagrams(session)
    return PreApprovedInstagramListResponse(
        status="OK",
        detail=[PreApprovedInstagramResult.model_validate(entry) for entry in entries],
    )


@router.post(
    "/pre-approved-instagrams",
    description=(
        "Pre-approve an Instagram handle for a first-time booking. With `client` (a regular client), "
        "her account is created at once and approved: the studio can book for her, and she only creates a password"
    ),
    status_code=status.HTTP_201_CREATED,
    responses={status.HTTP_409_CONFLICT: {"description": "Handle already pre-approved, or the client already exists"}},
)
def add_pre_approved_instagram(
    session: DatabaseSession, new_entry: NewPreApprovedInstagram
) -> PreApprovedInstagramResponse:
    entry = queries.create_pre_approved_instagram(session, new_entry.instagram)
    result = PreApprovedInstagramResult.model_validate(entry)

    if new_entry.client is not None:
        client = users.create_first_time_user(
            session,
            instagram=new_entry.instagram,
            name=new_entry.client.name,
            last_name=new_entry.client.last_name,
            email=new_entry.client.email,
            phone=new_entry.client.phone,
        )
        if client.id is None:
            raise RuntimeError("Client without id.")
        admin.set_client_approval(session, client.id, True, utc_now())
        result.client_id = client.id

    return PreApprovedInstagramResponse(status="OK", detail=result)


@router.put(
    "/pre-approved-instagrams/{entry_id}",
    description="Fix a pre-approved handle (e.g. a typo). A client account created with it is fixed too",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Entry does not exist"},
        status.HTTP_409_CONFLICT: {"description": "The new handle is already pre-approved or used by an account"},
    },
)
def change_pre_approved_instagram(
    session: DatabaseSession, entry_id: int, data: InstagramChange
) -> PreApprovedInstagramResponse:
    entry, client = admin.change_pre_approved_instagram(session, entry_id, data.instagram)
    result = PreApprovedInstagramResult.model_validate(entry)
    result.client_id = client.id if client is not None else None
    return PreApprovedInstagramResponse(status="OK", detail=result)


@router.delete(
    "/pre-approved-instagrams/{entry_id}",
    description="Remove a handle from the pre-approved list",
    responses={status.HTTP_404_NOT_FOUND: {"description": "Entry does not exist"}},
)
def remove_pre_approved_instagram(session: DatabaseSession, entry_id: int) -> MessageResponse:
    queries.delete_pre_approved_instagram(session, entry_id)
    return MessageResponse(status="OK", detail="Pre-approved Instagram removed")


@router.post(
    "/policies",
    description="Publish a new version of the booking policies",
    status_code=status.HTTP_201_CREATED,
    responses={status.HTTP_409_CONFLICT: {"description": "Version already exists"}},
)
def publish_policy(session: DatabaseSession, new_policy: NewPolicy) -> PolicyResponse:
    policy = policies.publish_policy(session, new_policy.version, new_policy.content)
    return PolicyResponse(status="OK", detail=PolicyResult.model_validate(policy))


@router.put(
    "/prices/service",
    description="Update the base price of a service (and nail size)",
    responses={status.HTTP_404_NOT_FOUND: {"description": "No price for this service and nail size"}},
)
def update_service_price(session: DatabaseSession, data: ServicePriceUpdate) -> ServicePriceResponse:
    price = prices.update_service_price(session, data.service, data.nail_size, data.amount)
    return ServicePriceResponse(status="OK", detail=ServicePriceResult.model_validate(price))


@router.put(
    "/prices/nail-art",
    description="Update the price of a nail art level",
    responses={status.HTTP_404_NOT_FOUND: {"description": "No price for this nail art level"}},
)
def update_nail_art_price(session: DatabaseSession, data: NailArtPriceUpdate) -> NailArtPriceResponse:
    price = prices.update_nail_art_price(session, data.nail_art_level, data.amount)
    return NailArtPriceResponse(status="OK", detail=NailArtPriceResult.model_validate(price))


@router.put(
    "/prices/addon",
    description="Update the price of an addon (broken nail, extra charm)",
    responses={status.HTTP_404_NOT_FOUND: {"description": "No price for this addon"}},
)
def update_addon_price(session: DatabaseSession, data: AddonPriceUpdate) -> AddonPriceResponse:
    price = prices.update_addon_price(session, data.addon, data.amount)
    return AddonPriceResponse(status="OK", detail=AddonPriceResult.model_validate(price))


@router.get("/schedule-exceptions", description="Schedule exceptions of a month")
def get_schedule_exceptions(
    session: DatabaseSession,
    year: Annotated[int, Query(ge=2026, le=2100)],
    month: Annotated[int, Query(ge=1, le=12)],
) -> ScheduleExceptionListResponse:
    first_day = date(year, month, 1)
    last_day = date(year, month, calendar.monthrange(year, month)[1])
    entries = schedule.list_exceptions(session, first_day, last_day)
    return ScheduleExceptionListResponse(
        status="OK",
        detail=[ScheduleExceptionResult.model_validate(entry) for entry in entries],
    )


@router.put(
    "/schedule-exceptions",
    description="Open or close a whole day (slot_time empty) or a single slot",
)
def set_schedule_exception(session: DatabaseSession, data: ScheduleExceptionSet) -> ScheduleExceptionResponse:
    if data.slot_time is not None and data.slot_time not in day_slots.slots_for_day(session, data.day):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "This time is not one of the slots of that day.")
    entry = schedule.set_exception(session, data.day, data.slot_time, data.is_open)

    warning = None
    if not data.is_open:
        booked = schedule.count_booked_slots(session, data.day, data.slot_time)
        if booked:
            warning = f"{booked} appointment(s) already booked in this period. They were not cancelled automatically."

    return ScheduleExceptionResponse(
        status="OK",
        detail=ScheduleExceptionResult.model_validate(entry),
        warning=warning,
    )


@router.delete(
    "/schedule-exceptions/{exception_id}",
    description="Remove an exception; the day goes back to the weekly default",
    responses={status.HTTP_404_NOT_FOUND: {"description": "Exception does not exist"}},
)
def remove_schedule_exception(session: DatabaseSession, exception_id: int) -> MessageResponse:
    schedule.delete_exception(session, exception_id)
    return MessageResponse(status="OK", detail="Schedule exception removed")


@router.get("/published-months", description="Published months, most recent first")
def get_published_months(session: DatabaseSession) -> PublishedMonthListResponse:
    entries = published_months.list_published_months(session)
    return PublishedMonthListResponse(
        status="OK",
        detail=[PublishedMonthResult.model_validate(entry) for entry in entries],
    )


@router.post(
    "/published-months",
    description="Publish a month's agenda: clients can book it. No email: the studio sends it with /notify",
    status_code=status.HTTP_201_CREATED,
    responses={status.HTTP_409_CONFLICT: {"description": "Month already published"}},
)
def publish_month(session: DatabaseSession, data: MonthPublish) -> MonthPublishedResponse:
    entry = published_months.publish_month(session, data.year, data.month)
    return MonthPublishedResponse(status="OK", detail=PublishedMonthResult.model_validate(entry))


@router.post(
    "/published-months/{year}/{month}/notify",
    description="Email the regular clients (who want it) that this month is open. Can be sent again",
    responses={status.HTTP_404_NOT_FOUND: {"description": "Month not published"}},
)
def notify_month(
    session: DatabaseSession, year: int, month: int, background_tasks: BackgroundTasks
) -> MonthNotifiedResponse:
    entry = published_months.get_published_month(session, year, month)
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Publish the month before telling the clients.")

    now = utc_now()
    subscribers = users.list_agenda_subscribers(session)
    recipients = [email for user in subscribers if (email := email_or_none(user.email_encrypted))]
    background_tasks.add_task(send_agenda_published, recipients, year, month)
    published_months.mark_notified(session, entry, now)

    return MonthNotifiedResponse(
        status="OK", detail=MonthNotified(year=year, month=month, notified_at=now, notified_clients=len(recipients))
    )


@router.get(
    "/agenda",
    description=(
        "The standard slots of a month as the clients see them (open or closed, booked or free), "
        "after the weekly rule and the exceptions. Read-only: change it with schedule-exceptions"
    ),
)
def get_agenda(
    session: DatabaseSession,
    year: Annotated[int, Query(ge=2026, le=2100)],
    month: Annotated[int, Query(ge=1, le=12)],
) -> AgendaMonthResponse:
    published = published_months.get_published_month(session, year, month)
    agenda = availability.month_agenda(session, year, month)
    booked_clients, booked_appointments = reports.month_bookings(session, year, month)
    return AgendaMonthResponse(
        status="OK",
        detail=AgendaMonth(
            year=year,
            month=month,
            published_at=published.published_at if published else None,
            notified_at=published.notified_at if published else None,
            days=[
                AgendaDay(
                    day=day,
                    slots=[AgendaSlotResult.model_validate(slot) for slot in info.slots],
                    custom_times=info.custom_times,
                )
                for day, info in agenda.items()
            ],
            booked_clients=booked_clients,
            booked_appointments=booked_appointments,
        ),
    )


@router.get(
    "/availability-preview",
    description="What clients will see for a month, even before it is published",
    status_code=status.HTTP_200_OK,
)
def get_availability_preview(
    session: DatabaseSession,
    year: Annotated[int, Query(ge=2026, le=2100)],
    month: Annotated[int, Query(ge=1, le=12)],
    nail_size: NailSize | None = None,
) -> AvailabilityPreviewResponse:
    slots = availability.available_slots(session, year, month, nail_size, require_published=False)
    return AvailabilityPreviewResponse(
        status="OK",
        detail=AvailabilityPreview(
            is_published=availability.is_month_published(session, year, month),
            days=AvailableDay.from_utc_slots(slots),
        ),
    )


@router.get(
    "/appointments",
    description="Get all appointments within a period",
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "The end date must be after the given start date"}
    },
)
def get_appointments(
    session: DatabaseSession,
    start_date: date,
    end_date: date,
    appointment_status: Annotated[AppointmentStatus | None, Query(alias="status")] = None,
) -> AdminAppointmentListResponse:

    if end_date < start_date:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "The end date must be after the given start date",
        )

    now = utc_now()
    appointments = list_appointments(session, start_date, end_date, appointment_status)

    results = [AdminAppointmentResult.from_row(appointment, user, now) for appointment, user in appointments]

    return AdminAppointmentListResponse(status="OK", detail=results)


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get(
    "/appointments/export",
    description=(
        "Every appointment of a period (Lisbon dates) as an Excel file, to open in Google Sheets: "
        "prices, deposit, what was received and a total. Up to 2 years at a time. "
        "With by_month, each month of the period comes in its own sheet"
    ),
    response_class=Response,
    responses={
        status.HTTP_200_OK: {"content": {XLSX: {}}, "description": "The .xlsx file"},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "Invalid period"},
    },
)
def export_appointments(
    session: DatabaseSession,
    start_date: date,
    end_date: date,
    language: Literal["pt", "en"] = "pt",
    by_month: bool = False,
) -> Response:
    if end_date < start_date:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The end date must be after the start date.")
    if (end_date - start_date).days > 731:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Export up to 2 years at a time.")

    rows = list_appointments(session, start_date, end_date)
    months = export.months_between(start_date, end_date) if by_month else None
    content = export.appointments_workbook(rows, language, settings.deposit_amount, months)
    filename = export.export_filename(start_date, end_date, language)
    return Response(
        content=content,
        media_type=XLSX,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post(
    "/appointments/{appointment_id}/deposit",
    description="Confirms that the deposit has been paid. Only the admin can approve this",
)
def confirm_deposit(
    session: DatabaseSession, appointment_id: int, background_tasks: BackgroundTasks
) -> AdminAppointmentResponse:
    now = utc_now()
    appointment, user, is_confirmed = admin.confirm_deposit(session, appointment_id, now)

    email = email_or_none(user.email_encrypted)
    if is_confirmed and email:
        background_tasks.add_task(
            send_deposit_confirmation,
            email,
            to_studio_time(appointment.scheduled_at).strftime("%d/%m/%Y %H:%M"),
        )

    return AdminAppointmentResponse(status="OK", detail=AdminAppointmentResult.from_row(appointment, user, now))


@router.post(
    "/appointments/{appointment_id}/cancel",
    description="Cancels an appointment on behalf of the studio. The client is notified by email",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Appointment does not exist"},
        status.HTTP_409_CONFLICT: {"description": "Appointment is no longer active or has already started"},
    },
)
def cancel_appointment(
    session: DatabaseSession,
    appointment_id: int,
    background_tasks: BackgroundTasks,
    admin: CurrentAdmin,
    data: StudioCancellation | None = None,
) -> AdminAppointmentResponse:
    if admin.id is None:
        raise RuntimeError("Authenticated admin without id.")

    now = utc_now()
    appointment, user = cancel_appointment_by_studio(session, appointment_id, admin.id, now)
    is_deposit_paid = appointment.deposit_paid_at is not None

    if email := email_or_none(user.email_encrypted):
        background_tasks.add_task(
            send_cancelled_by_studio_notification,
            email,
            to_studio_time(appointment.scheduled_at).strftime("%d/%m/%Y %H:%M"),
            is_deposit_paid,
            data.message if data else None,
        )

    return AdminAppointmentResponse(status="OK", detail=AdminAppointmentResult.from_row(appointment, user, now))


@router.post(
    "/appointments/{appointment_id}/estimate",
    description="Recalculates the price with what was actually done. Nothing is saved",
    responses={status.HTTP_404_NOT_FOUND: {"description": "Appointment does not exist"}},
)
def estimate_final_price(
    session: DatabaseSession, appointment_id: int, data: FinalPriceDetails
) -> FinalPriceEstimateResponse:
    service, price = admin.estimate_final_price(
        session,
        appointment_id,
        service=data.service,
        nail_size=data.nail_size,
        nail_art_level=data.nail_art_level,
        broken_nails=data.broken_nails,
        extra_charms=data.extra_charms,
        complete_removal=data.complete_removal,
    )
    return FinalPriceEstimateResponse(status="OK", detail=FinalPriceEstimate(service=service, price=price))


@router.post(
    "/appointments/{appointment_id}/complete",
    description="Marks a past appointment as completed, with what was really done and the price charged",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Appointment does not exist"},
        status.HTTP_409_CONFLICT: {"description": "Appointment is no longer active or has not started yet"},
    },
)
def complete_appointment(
    session: DatabaseSession, appointment_id: int, data: AppointmentCompletion
) -> AdminAppointmentResponse:
    now = utc_now()
    notes = (data.notes or "").strip() or None
    appointment, user = admin.complete_appointment(
        session,
        appointment_id,
        data.final_price,
        data.duration_minutes,
        notes,
        now,
        approve_client=data.approve_client,
        nail_art_level=data.nail_art_level,
        broken_nails=data.broken_nails,
        extra_charms=data.extra_charms,
        has_other_professional_nails=data.has_other_professional_nails,
    )
    return AdminAppointmentResponse(status="OK", detail=AdminAppointmentResult.from_row(appointment, user, now))


@router.post(
    "/appointments/{appointment_id}/no-show",
    description="Marks a past appointment as a no-show. The deposit, if paid, is not refunded",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Appointment does not exist"},
        status.HTTP_409_CONFLICT: {"description": "Appointment is no longer active or has not started yet"},
    },
)
def mark_no_show(session: DatabaseSession, appointment_id: int) -> AdminAppointmentResponse:
    now = utc_now()
    appointment, user = admin.mark_no_show(session, appointment_id, now)
    return AdminAppointmentResponse(status="OK", detail=AdminAppointmentResult.from_row(appointment, user, now))


@router.get("/clients", description="Search clients by name, Instagram, exact email or exact phone")
def search_clients(
    session: DatabaseSession,
    search: Annotated[str, Query(min_length=2, max_length=255)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> ClientListResponse:
    results = [ClientResult.from_user(user) for user in admin.search_clients(session, search, limit)]
    return ClientListResponse(status="OK", detail=results)


def refuse_unconfirmed_overlap(
    session: DatabaseSession, data: StudioAppointmentDetails, exclude: Appointment | None = None
) -> None:
    """
    The studio may book over another appointment (e.g. two clients at once), but only after
    seeing which ones: without confirm_overlap, a 409 lists them so the site can ask her.
    """
    if data.confirm_overlap:
        return
    taken = session.get(BookedSlot, data.scheduled_at)
    if taken is not None and (exclude is None or taken.appointment_id != exclude.id):
        # The exact time is taken: that is refused anyway, as already booked.
        return
    minutes = data.duration_minutes or settings.service_durations_minutes[data.service]
    if (
        exclude is not None
        and exclude.scheduled_at == data.scheduled_at
        and minutes <= schedule.duration_minutes(exclude)
    ):
        # Same time and not longer than before: nothing new overlaps (e.g. only the notes changed).
        return
    overlapping = availability.overlapping_appointments(
        session, data.scheduled_at, minutes, exclude_id=exclude.id if exclude else None
    )
    if not overlapping:
        return
    raise HTTPException(
        status.HTTP_409_CONFLICT,
        {
            "code": "overlap",
            "message": "This time overlaps other appointments.",
            "appointments": [
                {
                    "id": appointment.id,
                    "time": to_studio_time(appointment.scheduled_at).strftime("%H:%M"),
                    "end": to_studio_time(availability.appointment_end(appointment)).strftime("%H:%M"),
                    "client": admin.get_client(session, appointment.user_id).name,
                    "service": appointment.service.value,
                }
                for appointment in overlapping
            ],
        },
    )


@router.post(
    "/appointments",
    description=(
        "Book an appointment for a client at any day and time (past included). "
        "Send user_id for an existing client, or new_client to register a temporary one. "
        "Booking a removal closes the client's pending removal request"
    ),
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Client does not exist"},
        status.HTTP_409_CONFLICT: {
            "description": (
                "Time already booked, client already registered, or no policy. "
                "Or (detail.code 'overlap') it overlaps other appointments: send confirm_overlap to book it anyway"
            )
        },
    },
)
def book_appointment(
    session: DatabaseSession, data: StudioAppointment, background_tasks: BackgroundTasks
) -> AdminAppointmentResponse:
    current_policy = policies.get_current_policy(session)
    if current_policy is None or current_policy.id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "No booking policy is published yet.")
    if data.deposit_paid and not is_deposit_required(data.service):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "This service has no deposit.")

    # Before creating a new client: a refused booking must leave nothing behind.
    refuse_unconfirmed_overlap(session, data)

    if data.user_id is not None:
        client = admin.get_client(session, data.user_id)
    elif data.new_client is not None:
        client = users.create_first_time_user(
            session,
            instagram=data.new_client.instagram,
            name=data.new_client.name,
            last_name=data.new_client.last_name,
            email=data.new_client.email,
            phone=data.new_client.phone,
        )
    else:
        raise RuntimeError("StudioAppointment must have user_id or new_client.")

    if client.id is None:
        raise RuntimeError("Client without id.")

    now = utc_now()
    appointment = admin.book_appointment_by_studio(
        session,
        user_id=client.id,
        scheduled_at=data.scheduled_at,
        service=data.service,
        nail_size=data.nail_size,
        nail_art_level=data.nail_art_level,
        broken_nails=data.broken_nails,
        has_other_professional_nails=data.has_other_professional_nails,
        estimated_price=data.estimated_price,
        notes=data.notes,
        trade_item=data.trade_item,
        duration_minutes=data.duration_minutes,
        policy_id=current_policy.id,
        now=now,
        deposit_paid=data.deposit_paid,
    )

    # Squeeze-ins and past bookings get no email: the manicure has just talked to the client.
    # Nor does a regular client without an email yet: the studio tells her on Instagram.
    email = email_or_none(client.email_encrypted)
    if email and not admin.is_within_reminder_window(appointment.scheduled_at, now):
        background_tasks.add_task(
            send_booked_by_studio_notification,
            email,
            to_studio_time(appointment.scheduled_at).strftime("%d/%m/%Y %H:%M"),
            is_deposit_required(appointment.service),
            appointment.deposit_paid_at is not None,
        )

    return AdminAppointmentResponse(status="OK", detail=AdminAppointmentResult.from_row(appointment, client, now))


@router.get(
    "/payments", description="Pending deposits, refunds still to make and the cancellations of the last 30 days"
)
def get_payments(session: DatabaseSession) -> AdminPaymentsResponse:
    now = utc_now()

    def results(rows: list[tuple[Appointment, User]]) -> list[AdminAppointmentResult]:
        return [AdminAppointmentResult.from_row(appointment, user, now) for appointment, user in rows]

    return AdminPaymentsResponse(
        status="OK",
        detail=AdminPayments(
            pending_deposits=results(admin.pending_deposits(session, now)),
            refunds_due=results(admin.refunds_due(session)),
            recent_cancellations=results(admin.recent_cancellations(session, now)),
        ),
    )


@router.put(
    "/appointments/{appointment_id}/completed",
    description=(
        "Fix an appointment already completed: service, details, day and time, final price, "
        "how long it took or its notes. The client gets no email"
    ),
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Appointment does not exist"},
        status.HTTP_409_CONFLICT: {"description": "Not completed, or the new time is taken by another appointment"},
    },
)
def edit_completed_appointment(
    session: DatabaseSession, appointment_id: int, data: CompletedAppointmentDetails
) -> AdminAppointmentResponse:
    appointment = admin.edit_completed_appointment(session, appointment_id, **data.model_dump())
    client = admin.get_client(session, appointment.user_id)
    return AdminAppointmentResponse(status="OK", detail=AdminAppointmentResult.from_row(appointment, client, utc_now()))


@router.post(
    "/appointments/{appointment_id}/refund",
    description="Records that the studio gave the deposit back. Safe to repeat",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Appointment does not exist"},
        status.HTTP_409_CONFLICT: {"description": "No refund is due for this appointment"},
    },
)
def mark_deposit_refunded(session: DatabaseSession, appointment_id: int) -> AdminAppointmentResponse:
    now = utc_now()
    appointment, user = admin.mark_deposit_refunded(session, appointment_id, now)
    return AdminAppointmentResponse(status="OK", detail=AdminAppointmentResult.from_row(appointment, user, now))


@router.put(
    "/appointments/{appointment_id}/late-cancellation-refund",
    description=(
        "Allows (or takes back) a late cancellation with the deposit back: the client can then cancel "
        "on the site even less than 48h before, without losing the deposit"
    ),
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Appointment does not exist"},
        status.HTTP_409_CONFLICT: {"description": "Appointment is no longer active"},
    },
)
def set_late_cancellation_refund(
    session: DatabaseSession, appointment_id: int, data: LateCancellationRefund
) -> AdminAppointmentResponse:
    appointment, user = admin.set_late_cancellation_refund(session, appointment_id, data.allowed)
    return AdminAppointmentResponse(status="OK", detail=AdminAppointmentResult.from_row(appointment, user, utc_now()))


@router.get(
    "/clients/overview",
    description="All clients: registered (with password) or pending (without), with their visits",
)
def get_clients_overview(
    session: DatabaseSession, group: Literal["registered", "pending"] = "registered"
) -> ClientOverviewListResponse:
    rows = admin.clients_overview(session, registered=group == "registered", now=utc_now())
    return ClientOverviewListResponse(status="OK", detail=[client_overview(*row) for row in rows])


def client_overview(
    user: User, visits: int, last_visit: datetime | None, next_appointment: datetime | None, appointments: int
) -> ClientOverview:
    if user.id is None:
        raise RuntimeError("Client without id.")
    return ClientOverview(
        id=user.id,
        name=user.name,
        last_name=user.last_name,
        instagram=user.instagram,
        email=email_or_none(user.email_encrypted),
        phone=phone_or_none(user.phone_encrypted),
        is_active=user.is_active,
        email_verified=user.email_verified,
        approved=user.approved_at is not None,
        created_at=user.created_at,
        visits=visits,
        last_visit=last_visit,
        next_appointment=next_appointment,
        can_delete=not user.is_active and appointments == 0,
    )


def client_profile(session: DatabaseSession, user: User) -> ClientProfile:
    """Her details, her totals and every appointment, with the same rules as the rest of the admin."""
    if user.id is None:
        raise RuntimeError("Client without id.")
    now = utc_now()
    appointments = admin.client_appointments(session, user.id)
    completed = [a for a in appointments if a.status == AppointmentStatus.COMPLETED]
    upcoming = [a.scheduled_at for a in appointments if a.status in schedule.ACTIVE_STATUSES and a.scheduled_at > now]
    return ClientProfile(
        client=client_overview(
            user,
            len(completed),
            max((a.scheduled_at for a in completed), default=None),
            min(upcoming, default=None),
            len(appointments),
        ),
        studio_notes=user.studio_notes,
        total_spent=sum((a.final_price or a.estimated_price for a in completed), Decimal(0)),
        no_shows=sum(1 for a in appointments if a.status == AppointmentStatus.NO_SHOW),
        cancellations=sum(1 for a in appointments if a.status == AppointmentStatus.CANCELLED),
        appointments=[AdminAppointmentResult.from_row(a, user, now) for a in appointments],
    )


@router.get(
    "/reports",
    description="Month by month in a year (Lisbon time): completed appointments, hours worked and income",
)
def get_year_report(session: DatabaseSession, year: Annotated[int, Query(ge=2026, le=2100)]) -> YearReportResponse:
    month_reports = reports.year_report(session, year)
    months = [
        MonthReportResult(
            **period_summary(report),
            month=report.month,
            completed=report.completed,
            worked_minutes=report.worked_minutes,
            services_revenue=report.services_revenue,
            kept_deposits=report.kept_deposits,
            kept_deposits_revenue=report.kept_deposits_revenue,
            total_revenue=report.total_revenue,
            no_shows=report.no_shows,
            cancellations=report.cancellations,
            by_service=[
                ServiceReport(
                    service=service,
                    completed=totals.completed,
                    worked_minutes=totals.worked_minutes,
                    revenue=totals.revenue,
                )
                for service, totals in report.by_service.items()
            ],
            expenses=report.expenses,
            expenses_by_category=[
                CategoryExpenses(category=category, amount=amount)
                for category, amount in report.expenses_by_category.items()
            ],
            profit=report.profit,
            trades=report.trades,
            trade_minutes=report.trade_minutes,
            trades_by_item=[
                TradeReport(trade_item=item, completed=totals.completed, worked_minutes=totals.worked_minutes)
                for item, totals in report.trades_by_item.items()
            ],
        )
        for report in month_reports
    ]
    year_total = reports.whole_year(month_reports)
    totals = YearTotals(
        **period_summary(year_total),
        completed=year_total.completed,
        worked_minutes=year_total.worked_minutes,
        total_revenue=year_total.total_revenue,
        expenses=year_total.expenses,
        profit=year_total.profit,
        trades=year_total.trades,
    )
    return YearReportResponse(
        status="OK",
        detail=YearReport(year=year, deposit_amount=settings.deposit_amount, months=months, totals=totals),
    )


def period_summary(report: reports.PeriodReport) -> dict[str, Any]:
    """The fields shared by a month and the year (PeriodSummary), checked by Pydantic once here."""
    return PeriodSummary(
        clients=report.clients,
        days_worked=report.days_worked,
        revenue_per_hour=report.revenue_per_hour,
        average_per_client=report.average_per_client,
        average_per_day=report.average_per_day,
        cost_per_client=report.cost_per_client,
        profit_per_client=report.profit_per_client,
        booked_clients=report.booked_clients,
        clients_to_complete=report.clients_to_complete,
        booked_appointments=report.booked_appointments,
        deposits_received=report.deposits_received,
        deposits_received_amount=report.deposits_received_amount,
        booked_value=report.booked_value,
    ).model_dump()


@router.get(
    "/clients/{client_id}",
    description="A client's profile: details, totals and the full history",
    responses={status.HTTP_404_NOT_FOUND: {"description": "Client does not exist"}},
)
def get_client_profile(session: DatabaseSession, client_id: int) -> ClientProfileResponse:
    return ClientProfileResponse(status="OK", detail=client_profile(session, admin.get_client(session, client_id)))


@router.delete(
    "/clients/{client_id}",
    description="Delete a pending client (no password) who never had an appointment, e.g. one added by mistake",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Client does not exist"},
        status.HTTP_409_CONFLICT: {"description": "She has a password, or has appointments"},
    },
)
def delete_client(session: DatabaseSession, client_id: int) -> MessageResponse:
    admin.delete_pending_client(session, client_id)
    return MessageResponse(status="OK", detail="Client deleted")


@router.put(
    "/clients/{client_id}/approval",
    description="Allow (or stop allowing) a client to come back: only approved clients can create a password",
    responses={status.HTTP_404_NOT_FOUND: {"description": "Client does not exist"}},
)
def set_client_approval(session: DatabaseSession, client_id: int, data: ClientApproval) -> ClientProfileResponse:
    user = admin.set_client_approval(session, client_id, data.approved, utc_now())
    return ClientProfileResponse(status="OK", detail=client_profile(session, user))


@router.put(
    "/clients/{client_id}/instagram",
    description="Fix a client's Instagram (e.g. a typo). Her pre-approved entry is fixed too, so she can still check in",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Client does not exist"},
        status.HTTP_409_CONFLICT: {"description": "The handle is used by another account"},
    },
)
def set_client_instagram(session: DatabaseSession, client_id: int, data: InstagramChange) -> ClientProfileResponse:
    user = admin.change_client_instagram(session, client_id, data.instagram)
    return ClientProfileResponse(status="OK", detail=client_profile(session, user))


@router.put(
    "/clients/{client_id}/notes",
    description="The studio's private notes about a client (never shown to her). Empty text clears them",
    responses={status.HTTP_404_NOT_FOUND: {"description": "Client does not exist"}},
)
def set_client_notes(session: DatabaseSession, client_id: int, data: ClientNotes) -> ClientProfileResponse:
    user = admin.set_client_notes(session, client_id, data.notes)
    return ClientProfileResponse(status="OK", detail=client_profile(session, user))


@router.put(
    "/day-slots",
    description=(
        "Sets the slots of one day (e.g. 10:00, 14:00, 16:00 instead of the usual ones). "
        "An empty list goes back to the default slots. Bookings already made are kept"
    ),
)
def set_day_slots(session: DatabaseSession, data: DaySlotsSet) -> DaySlotsResponse:
    before = day_slots.slots_for_day(session, data.day)
    after = day_slots.set_day_slots(session, data.day, data.slot_times)

    # Bookings at a time that no longer exists are not moved: tell the manicure.
    removed = [slot_time for slot_time in before if slot_time not in after]
    booked = sum(schedule.count_booked_slots(session, data.day, slot_time) for slot_time in removed)
    warning = (
        f"{booked} appointment(s) are booked at a time removed from this day. They were kept: move or cancel them."
        if booked
        else None
    )
    return DaySlotsResponse(status="OK", detail=after, warning=warning)


@router.get("/removal-requests", description="Removal requests still without a day and time, the oldest first")
def get_removal_requests(session: DatabaseSession) -> AdminRemovalRequestListResponse:
    return AdminRemovalRequestListResponse(
        status="OK",
        detail=[
            AdminRemovalRequestResult.from_row(request, user)
            for request, user in removal_requests.list_pending_requests(session)
        ],
    )


@router.post(
    "/removal-requests/{request_id}/dismiss",
    description="Take a request off the list without booking it (e.g. the client gave up). No email is sent",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Request does not exist"},
        status.HTTP_409_CONFLICT: {"description": "Already scheduled or dismissed"},
    },
)
def dismiss_removal_request(session: DatabaseSession, request_id: int) -> MessageResponse:
    removal_requests.dismiss_request(session, request_id, utc_now())
    return MessageResponse(status="OK", detail="Removal request dismissed")


@router.get("/expenses", description="The expenses of a month (Lisbon dates)")
def get_expenses(
    session: DatabaseSession,
    year: Annotated[int, Query(ge=2026, le=2100)],
    month: Annotated[int, Query(ge=1, le=12)],
) -> ExpenseListResponse:
    first_day = date(year, month, 1)
    last_day = date(year, month, calendar.monthrange(year, month)[1])
    entries = expenses.list_expenses(session, first_day, last_day)
    return ExpenseListResponse(status="OK", detail=[ExpenseResult.model_validate(entry) for entry in entries])


@router.post("/expenses", description="Record an expense", status_code=status.HTTP_201_CREATED)
def add_expense(session: DatabaseSession, data: ExpenseSet) -> ExpenseResponse:
    entry = expenses.create_expense(session, data.day, data.description, data.category, data.amount, data.notes)
    return ExpenseResponse(status="OK", detail=ExpenseResult.model_validate(entry))


@router.put(
    "/expenses/{expense_id}",
    description="Correct an expense",
    responses={status.HTTP_404_NOT_FOUND: {"description": "Expense does not exist"}},
)
def change_expense(session: DatabaseSession, expense_id: int, data: ExpenseSet) -> ExpenseResponse:
    entry = expenses.update_expense(
        session, expense_id, data.day, data.description, data.category, data.amount, data.notes
    )
    return ExpenseResponse(status="OK", detail=ExpenseResult.model_validate(entry))


@router.delete(
    "/expenses/{expense_id}",
    description="Remove an expense",
    responses={status.HTTP_404_NOT_FOUND: {"description": "Expense does not exist"}},
)
def remove_expense(session: DatabaseSession, expense_id: int) -> MessageResponse:
    expenses.delete_expense(session, expense_id)
    return MessageResponse(status="OK", detail="Expense removed")


@router.put(
    "/appointments/{appointment_id}",
    description=(
        "Change an active appointment: day and time (any, past included), service, price or notes. "
        "When the time changes, the client gets an email and the reminder starts again"
    ),
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Appointment does not exist"},
        status.HTTP_409_CONFLICT: {
            "description": (
                "Not active anymore, or the new time is already booked. "
                "Or (detail.code 'overlap') it overlaps other appointments: send confirm_overlap to change it anyway"
            )
        },
    },
)
def change_appointment(
    session: DatabaseSession,
    appointment_id: int,
    data: StudioAppointmentDetails,
    background_tasks: BackgroundTasks,
) -> AdminAppointmentResponse:
    current = session.get(Appointment, appointment_id)
    if current is not None:
        refuse_unconfirmed_overlap(session, data, exclude=current)

    now = utc_now()
    changed = admin.change_appointment_by_studio(
        session,
        appointment_id,
        scheduled_at=data.scheduled_at,
        service=data.service,
        nail_size=data.nail_size,
        nail_art_level=data.nail_art_level,
        broken_nails=data.broken_nails,
        has_other_professional_nails=data.has_other_professional_nails,
        estimated_price=data.estimated_price,
        notes=data.notes,
        trade_item=data.trade_item,
        duration_minutes=data.duration_minutes,
        now=now,
    )
    appointment = changed.appointment
    client = admin.get_client(session, appointment.user_id)

    # As when booking: a move into the next hours was just agreed with the client, no email needed.
    email = email_or_none(client.email_encrypted)
    if email and changed.time_changed and not admin.is_within_reminder_window(appointment.scheduled_at, now):
        background_tasks.add_task(
            send_changed_by_studio_notification,
            email,
            to_studio_time(changed.previous_scheduled_at).strftime("%d/%m/%Y %H:%M"),
            to_studio_time(appointment.scheduled_at).strftime("%d/%m/%Y %H:%M"),
            booking_details(appointment),
        )

    return AdminAppointmentResponse(status="OK", detail=AdminAppointmentResult.from_row(appointment, client, now))
