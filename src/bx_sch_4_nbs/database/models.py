from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import Column, DateTime, Numeric, Text, UniqueConstraint, func
from sqlmodel import Field, SQLModel

from bx_sch_4_nbs.database.types import (
    Addon,
    AppointmentStatus,
    CancellationReason,
    ExpenseCategory,
    NailArtLevel,
    NailSize,
    RemovalRequestStatus,
    Service,
    TradeItem,
    UserRole,
    VerificationPurpose,
)


class User(SQLModel, table=True):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("email_hash", name="uc_users_email_hash"),
        UniqueConstraint("phone_hash", name="uc_users_phone_hash"),
        UniqueConstraint("instagram", name="uc_users_instagram"),
    )

    id: int | None = Field(description="Primary key", default=None, primary_key=True)
    instagram: str | None = Field(
        description="Instagram handle, normalized (lowercase, without @)",
        default=None,
        max_length=255,
        nullable=True,
    )
    name: str = Field(description="First name", max_length=255, nullable=False)
    last_name: str = Field(description="Last name", max_length=255, nullable=False)
    # Email and phone are empty only for a regular client the studio created from her Instagram:
    # she fills them in at her check-in. Until then she gets no emails.
    email_encrypted: str | None = Field(
        default=None, description="Email encrypted with Fernet", max_length=512, nullable=True
    )
    email_hash: str | None = Field(
        default=None,
        description="Deterministic hash of the email, used for lookup",
        max_length=64,
        nullable=True,
    )
    phone_encrypted: str | None = Field(
        default=None, description="Phone encrypted with Fernet", max_length=512, nullable=True
    )
    phone_hash: str | None = Field(
        default=None,
        description="Deterministic hash of the phone, used for lookup",
        max_length=64,
        nullable=True,
    )
    role: UserRole = Field(description="User or super admin", default=UserRole.USER, nullable=False)
    password_hash: str | None = Field(
        description="Password hash; null until the client becomes regular",
        default=None,
        max_length=255,
        nullable=True,
    )
    is_active: bool = Field(
        description="True for regular clients (with password)",
        default=False,
        nullable=False,
    )
    email_verified: bool = Field(
        description="True after the client confirms the email code",
        default=False,
        nullable=False,
    )
    password_changed_at: datetime | None = Field(
        description="When the password was last set (UTC): login tokens issued before it stop working",
        default=None,
        nullable=True,
    )
    created_at: datetime | None = Field(
        description="Timestamp of when the record was created",
        default=None,
        sa_column=Column(DateTime, nullable=False, server_default=func.current_timestamp()),
    )
    updated_at: datetime | None = Field(
        description="Timestamp of when the record was last updated",
        default=None,
        sa_column=Column(
            DateTime,
            nullable=False,
            server_default=func.current_timestamp(),
            onupdate=func.current_timestamp(),
        ),
    )
    wants_agenda_emails: bool = Field(
        description="False when the client unsubscribes from agenda notifications",
        default=True,
        nullable=False,
    )
    studio_notes: str | None = Field(
        default=None,
        description="The studio's private notes about the client (preferences...); never shown to her",
        sa_column=Column(Text, nullable=True),
    )
    approved_at: datetime | None = Field(
        description="When the studio allowed this client to come back (create a password); empty = not allowed",
        default=None,
        nullable=True,
    )
    deleted_at: datetime | None = Field(
        description=(
            "When the account was deleted (by her, or after 2 years without appointments): her personal data is "
            "gone, and only her past appointments stay, without her name, for the studio's accounts"
        ),
        default=None,
        nullable=True,
    )


class PreApprovedInstagram(SQLModel, table=True):
    __tablename__ = "pre_approved_instagrams"
    __table_args__ = (UniqueConstraint("instagram", name="uc_pre_approved_instagram"),)

    id: int | None = Field(default=None, primary_key=True)
    instagram: str = Field(max_length=255, nullable=False)
    created_at: datetime | None = Field(
        description="Timestamp of when the record was created",
        default=None,
        sa_column=Column(DateTime, nullable=False, server_default=func.current_timestamp()),
    )


class Appointment(SQLModel, table=True):
    __tablename__ = "appointments"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", nullable=False, ondelete="RESTRICT")
    scheduled_at: datetime = Field(description="Start of the appointment, in UTC", nullable=False, index=True)
    status: AppointmentStatus = Field(default=AppointmentStatus.SCHEDULED, nullable=False)
    service: Service = Field(nullable=False)
    nail_size: NailSize | None = Field(default=None, nullable=True)
    nail_art_level: NailArtLevel | None = Field(default=None, nullable=True)
    broken_nails: int = Field(default=0, nullable=False)
    extra_charms: int = Field(
        default=0,
        description="Only known when completed: the client does not choose them when booking",
        nullable=False,
        sa_column_kwargs={"server_default": "0"},
    )
    has_other_professional_nails: bool = Field(default=False, nullable=False)
    estimated_price: Decimal = Field(sa_column=Column(Numeric(10, 2), nullable=False))
    final_price: Decimal | None = Field(default=None, sa_column=Column(Numeric(10, 2), nullable=True))
    duration_minutes: int | None = Field(
        default=None,
        description="Real duration, recorded when completed; for a trade, also the one planned when booking",
        nullable=True,
    )
    trade_item: TradeItem | None = Field(default=None, description="Trades only: nails or press-ons", nullable=True)
    policy_id: int = Field(foreign_key="policies.id", nullable=False, ondelete="RESTRICT")
    policies_accepted_at: datetime | None = Field(
        default=None,
        description="Empty when the studio booked it: the policies were sent by email, not accepted",
        nullable=True,
    )
    deposit_paid_at: datetime | None = Field(default=None, nullable=True)
    deposit_refunded_at: datetime | None = Field(
        default=None, description="When the studio gave the deposit back", nullable=True
    )
    late_cancellation_refund: bool = Field(
        default=False,
        description="The studio allowed it: the client can cancel even less than 48h before and get the deposit back",
        nullable=False,
        sa_column_kwargs={"server_default": "0"},
    )
    attendance_confirmed_at: datetime | None = Field(default=None, nullable=True)
    reminder_sent_at: datetime | None = Field(default=None, nullable=True)
    cancelled_at: datetime | None = Field(default=None, nullable=True)
    cancelled_by: int | None = Field(foreign_key="users.id", default=None, nullable=True, ondelete="SET NULL")
    cancellation_reason: CancellationReason | None = Field(default=None, nullable=True)
    notes: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    completion_notes: str | None = Field(
        default=None, description="What the manicure wrote when completing", sa_column=Column(Text, nullable=True)
    )
    created_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=False, server_default=func.current_timestamp()),
    )
    updated_at: datetime | None = Field(
        default=None,
        sa_column=Column(
            DateTime,
            nullable=False,
            server_default=func.current_timestamp(),
            onupdate=func.current_timestamp(),
        ),
    )


class RemovalRequest(SQLModel, table=True):
    """A client asked for a removal. The studio agrees the time with her on Instagram and books it."""

    __tablename__ = "removal_requests"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", nullable=False, ondelete="CASCADE")
    status: RemovalRequestStatus = Field(default=RemovalRequestStatus.PENDING, nullable=False, index=True)
    notes: str | None = Field(
        default=None, description="What the client wrote (optional)", sa_column=Column(Text, nullable=True)
    )
    appointment_id: int | None = Field(
        foreign_key="appointments.id",
        default=None,
        description="The removal the studio booked for this request",
        nullable=True,
        ondelete="CASCADE",
    )
    created_at: datetime = Field(description="When the client asked, in UTC", nullable=False)
    closed_at: datetime | None = Field(default=None, description="When it was booked or dismissed", nullable=True)


class UserProfile(SQLModel, table=True):
    __tablename__ = "user_profiles"

    user_id: int = Field(foreign_key="users.id", nullable=False, primary_key=True, ondelete="CASCADE")
    nail_type: str | None = Field(default=None, max_length=255, nullable=True)
    cuticle_type: str | None = Field(default=None, max_length=255, nullable=True)
    notes: str | None = Field(sa_column=Column(Text, nullable=True, default=None))
    appointment_frequency_weeks: Decimal | None = Field(default=None, nullable=True)


class VerificationCode(SQLModel, table=True):
    __tablename__ = "verification_codes"
    __table_args__ = (UniqueConstraint("user_id", "purpose", name="uc_verification_codes_user_purpose"),)

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", nullable=False, ondelete="CASCADE")
    purpose: VerificationPurpose = Field(nullable=False)
    code_hash: str = Field(max_length=64, nullable=False)
    # Email change: the new email (encrypted) waits here until its code is confirmed.
    pending_value_encrypted: str | None = Field(default=None, max_length=512, nullable=True)
    attempts: int = Field(default=0, nullable=False)
    sent_at: datetime = Field(nullable=False)
    expires_at: datetime = Field(nullable=False)


class ServicePrice(SQLModel, table=True):
    __tablename__ = "service_prices"
    __table_args__ = (UniqueConstraint("service", "nail_size", name="uc_service_prices_service_size"),)

    id: int | None = Field(default=None, primary_key=True)
    service: Service = Field(nullable=False)
    nail_size: NailSize | None = Field(default=None, nullable=True)
    amount: Decimal = Field(sa_column=Column(Numeric(10, 2), nullable=False))
    updated_at: datetime | None = Field(
        default=None,
        sa_column=Column(
            DateTime,
            nullable=False,
            server_default=func.current_timestamp(),
            onupdate=func.current_timestamp(),
        ),
    )


class NailArtPrice(SQLModel, table=True):
    __tablename__ = "nail_art_prices"

    nail_art_level: NailArtLevel = Field(primary_key=True)
    amount: Decimal = Field(sa_column=Column(Numeric(10, 2), nullable=False))
    updated_at: datetime | None = Field(
        default=None,
        sa_column=Column(
            DateTime,
            nullable=False,
            server_default=func.current_timestamp(),
            onupdate=func.current_timestamp(),
        ),
    )


class AddonPrice(SQLModel, table=True):
    __tablename__ = "addon_prices"

    addon: Addon = Field(primary_key=True)
    amount: Decimal = Field(sa_column=Column(Numeric(10, 2), nullable=False))
    updated_at: datetime | None = Field(
        default=None,
        sa_column=Column(
            DateTime,
            nullable=False,
            server_default=func.current_timestamp(),
            onupdate=func.current_timestamp(),
        ),
    )


class Policy(SQLModel, table=True):
    __tablename__ = "policies"
    __table_args__ = (UniqueConstraint("version", name="uc_policies_version"),)

    id: int | None = Field(default=None, primary_key=True)
    version: str = Field(max_length=20, nullable=False)
    content: str = Field(sa_column=Column(Text, nullable=False))
    published_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=False, server_default=func.current_timestamp()),
    )


class BookedSlot(SQLModel, table=True):
    __tablename__ = "booked_slots"

    slot_at: datetime = Field(description="Occupied slot start, in UTC", primary_key=True)
    appointment_id: int = Field(foreign_key="appointments.id", nullable=False, ondelete="CASCADE", index=True)


class ScheduleException(SQLModel, table=True):
    __tablename__ = "schedule_exceptions"
    __table_args__ = (UniqueConstraint("day", "slot_time", name="uc_schedule_exceptions_day_slot"),)

    id: int | None = Field(default=None, primary_key=True)
    day: date = Field(description="Salon local date", nullable=False, index=True)
    slot_time: time | None = Field(
        description="Salon local time; empty means the whole day", default=None, nullable=True
    )
    is_open: bool = Field(nullable=False)


class DaySlot(SQLModel, table=True):
    """The slots of one specific day, when they differ from settings.appointment_slots."""

    __tablename__ = "day_slots"
    __table_args__ = (UniqueConstraint("day", "slot_time", name="uc_day_slots_day_slot"),)

    id: int | None = Field(default=None, primary_key=True)
    day: date = Field(description="Salon local date", nullable=False, index=True)
    slot_time: time = Field(description="Salon local time", nullable=False)


class PublishedMonth(SQLModel, table=True):
    __tablename__ = "published_months"

    year: int = Field(primary_key=True)
    month: int = Field(primary_key=True)
    published_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=False, server_default=func.current_timestamp()),
    )
    # When the studio last emailed the regular clients that this month is open (she chooses when).
    notified_at: datetime | None = Field(default=None, nullable=True)


class Expense(SQLModel, table=True):
    """Money the studio spent: products, material, bills... Used for the profit in the reports."""

    __tablename__ = "expenses"

    id: int | None = Field(default=None, primary_key=True)
    day: date = Field(description="Salon local date", nullable=False, index=True)
    description: str = Field(max_length=200, nullable=False)
    category: ExpenseCategory = Field(nullable=False)
    amount: Decimal = Field(sa_column=Column(Numeric(10, 2), nullable=False))
    notes: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    created_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=False, server_default=func.current_timestamp()),
    )
