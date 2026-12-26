from datetime import time
from typing import Literal, TypeVar

from pydantic import BaseModel

from bx_sch_4_nbs.routers.schemas import admin, appointments, auth, prices, removal_requests, schedule

T = TypeVar("T")


class Page[T](BaseModel):
    items: list[T]
    page_number: int
    page_content_size: int
    total: int
    size: int


class BaseResponse[T](BaseModel):
    status: Literal["OK", "KO"]
    detail: T


class BaseResponseWithWarning[T](BaseResponse[T]):
    warning: str | None = None


MessageResponse = BaseResponse[str]
PreApprovedInstagramResponse = BaseResponse[admin.PreApprovedInstagramResult]
PreApprovedInstagramListResponse = BaseResponse[list[admin.PreApprovedInstagramResult]]
CodeSentResponse = BaseResponse[auth.CodeSent]
TokenResponse = BaseResponse[auth.TokenResult]
UserResponse = BaseResponse[auth.UserResult]
AvailabilityResponse = BaseResponse[list[appointments.AvailableDay]]
PolicyResponse = BaseResponse[admin.PolicyResult]
PriceListResponse = BaseResponse[prices.PriceList]
ServicePriceResponse = BaseResponse[prices.ServicePriceResult]
NailArtPriceResponse = BaseResponse[prices.NailArtPriceResult]
AddonPriceResponse = BaseResponse[prices.AddonPriceResult]
ScheduleExceptionResponse = BaseResponseWithWarning[schedule.ScheduleExceptionResult]
ScheduleExceptionListResponse = BaseResponse[list[schedule.ScheduleExceptionResult]]
MonthPublishedResponse = BaseResponse[schedule.PublishedMonthResult]
MonthNotifiedResponse = BaseResponse[schedule.MonthNotified]
PublishedMonthListResponse = BaseResponse[list[schedule.PublishedMonthResult]]
AvailabilityPreviewResponse = BaseResponse[appointments.AvailabilityPreview]
EstimateResponse = BaseResponse[appointments.EstimateResult]
NewAppointmentResponse = BaseResponse[appointments.BookingResult]
CancellationResponse = BaseResponse[appointments.CancellationResult]
AppointmentResponse = BaseResponse[appointments.AppointmentResult]
AdminAppointmentListResponse = BaseResponse[list[admin.AdminAppointmentResult]]
AdminAppointmentResponse = BaseResponse[admin.AdminAppointmentResult]
FinalPriceEstimateResponse = BaseResponse[admin.FinalPriceEstimate]
ClientListResponse = BaseResponse[list[admin.ClientResult]]
AppointmentListResponse = BaseResponse[list[appointments.AppointmentResult]]
AgendaMonthResponse = BaseResponse[schedule.AgendaMonth]
AdminPaymentsResponse = BaseResponse[admin.AdminPayments]
ClientOverviewListResponse = BaseResponse[list[admin.ClientOverview]]
YearReportResponse = BaseResponse[admin.YearReport]
ClientProfileResponse = BaseResponse[admin.ClientProfile]
DaySlotsResponse = BaseResponseWithWarning[list[time]]
ExpenseResponse = BaseResponse[admin.ExpenseResult]
ExpenseListResponse = BaseResponse[list[admin.ExpenseResult]]
RemovalRequestResponse = BaseResponse[removal_requests.RemovalRequestResult]
PendingRemovalRequestResponse = BaseResponse[removal_requests.RemovalRequestResult | None]
AdminRemovalRequestListResponse = BaseResponse[list[removal_requests.AdminRemovalRequestResult]]
