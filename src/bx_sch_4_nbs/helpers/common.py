import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from bx_sch_4_nbs.config import settings

INSTAGRAM_PATTERN = re.compile(r"[a-z0-9._]{1,30}")
APPOINTMENTS_TZ = ZoneInfo(settings.appointments_timezone)


def normalize_instagram(handle: str) -> str:
    return handle.strip().lstrip("@").lower()


def blank_to_none(text: str | None) -> str | None:
    """Optional text typed in a form: without the spaces around it, and None when nothing is left."""
    return (text or "").strip() or None


def utc_now() -> datetime:
    # Whole seconds only: MySQL DATETIME has no fractional seconds, so the value kept in Python
    # must match exactly what gets stored (MySQL would otherwise round the fraction).
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def parse_instagram(handle: str) -> str:
    normalized = normalize_instagram(handle)
    if not INSTAGRAM_PATTERN.fullmatch(normalized):
        raise ValueError("Invalid Instagram handle")
    return normalized


def mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    return f"{local[0]}***@{domain}"


def mask_phone(phone: str) -> str:
    """+351912345678 -> +351*****678: enough to recognise it in an email."""
    return f"{phone[:4]}{'*' * max(len(phone) - 7, 0)}{phone[-3:]}"


def to_studio_time(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(APPOINTMENTS_TZ)


def to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=APPOINTMENTS_TZ)
    return value.astimezone(UTC).replace(tzinfo=None)
