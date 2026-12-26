from datetime import date, datetime
from decimal import Decimal
from itertools import groupby
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from bx_sch_4_nbs.database.queries.schedule import ACTIVE_STATUSES, is_change_window_open, is_deposit_required
from bx_sch_4_nbs.database.types import (
    STUDIO_ONLY_SERVICES,
    STUDIO_SCHEDULED_SERVICES,
    AppointmentStatus,
    CancellationReason,
    NailArtLevel,
    NailSize,
    Service,
    TradeItem,
)
from bx_sch_4_nbs.helpers.common import to_studio_time, to_utc, utc_now
from bx_sch_4_nbs.routers.schemas.types import StudioDatetime, UtcDatetime


class AvailableDay(BaseModel):
    day: date
    slots: list[datetime]

    @classmethod
    def from_utc_slots(cls, slots: list[datetime]) -> list[AvailableDay]:
        studio_slots = [to_studio_time(slot) for slot in slots]
        return [
            cls(day=day, slots=list(day_slots))
            for day, day_slots in groupby(studio_slots, key=lambda slot: slot.date())
        ]


class AvailabilityPreview(BaseModel):
    is_published: bool
    days: list[AvailableDay]


class ServiceDetails(BaseModel):
    """What the client wants done. With a date, it becomes AppointmentDetails."""

    service: Service
    nail_size: NailSize | None = None
    nail_art_level: NailArtLevel | None = None
    broken_nails: int = Field(default=0, ge=0, le=10)
    has_other_professional_nails: bool = False

    @model_validator(mode="after")
    def validate_service_fields(self) -> Self:
        if self.service in STUDIO_ONLY_SERVICES:
            raise ValueError("This service can only be booked by the studio.")
        if self.service == Service.REMOVAL:
            if self.nail_size is not None or self.nail_art_level is not None or self.broken_nails:
                raise ValueError("Removal does not take nail size, nail art level or broken nails.")
        elif self.nail_size is None or self.nail_art_level is None:
            raise ValueError("Nail size and nail art level are required for this service.")
        return self


class AppointmentDetails(ServiceDetails):
    scheduled_at: UtcDatetime

    @model_validator(mode="after")
    def refuse_studio_scheduled_services(self) -> Self:
        """The price of a removal is public, but its day and time are agreed with the studio."""
        if self.service in STUDIO_SCHEDULED_SERVICES:
            raise ValueError(
                "Send a removal request on the site, and a message to @nailsbyscooby on Instagram to agree the time."
            )
        return self


class PossibleExtraResult(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    description: str
    amount: Decimal
    per_unit: bool


class EstimateResult(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    service: Service
    estimated_price: Decimal
    possible_extras: list[PossibleExtraResult]
    note: str | None


class NewAppointment(AppointmentDetails):
    policy_id: int
    accept_policies: Literal[True]


class AppointmentResult(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    scheduled_at: StudioDatetime
    status: AppointmentStatus
    service: Service
    nail_size: NailSize | None
    nail_art_level: NailArtLevel | None
    trade_item: TradeItem | None
    broken_nails: int
    has_other_professional_nails: bool
    estimated_price: Decimal
    final_price: Decimal | None
    policies_accepted_at: StudioDatetime | None
    deposit_paid_at: StudioDatetime | None
    attendance_confirmed_at: StudioDatetime | None
    cancelled_at: StudioDatetime | None
    cancelled_by: int | None
    cancellation_reason: CancellationReason | None
    # The studio allowed it: she can cancel even less than 48h before and get the deposit back.
    late_cancellation_refund: bool

    @computed_field
    @property
    def deposit_required(self) -> bool:
        """Whether this service needs the deposit at all (the rule stays here, not in the frontend)."""
        return is_deposit_required(self.service)

    @computed_field
    @property
    def can_change(self) -> bool:
        """Whether the client can still change it herself (the rule stays here, not in the frontend)."""
        return (
            self.status in ACTIVE_STATUSES
            and self.service not in STUDIO_SCHEDULED_SERVICES
            and is_change_window_open(to_utc(self.scheduled_at), utc_now())
        )


class BookingResult(BaseModel):
    appointment: AppointmentResult
    possible_extras: list[PossibleExtraResult]
    note: str | None


class CancellationRequest(BaseModel):
    accept_deposit_loss: bool = False


class CancellationResult(BaseModel):
    appointment: AppointmentResult
    deposit_refund_due: bool


class AttendanceConfirmation(BaseModel):
    token: str
