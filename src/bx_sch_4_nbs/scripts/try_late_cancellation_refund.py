"""
The studio allows a late cancellation with the deposit back (the client had told her):
the client then cancels on the site less than 48h before without losing the deposit.
"""

from datetime import timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from bx_sch_4_nbs.database.helpers import engine, get_session
from bx_sch_4_nbs.database.models import Appointment, Policy, User
from bx_sch_4_nbs.database.queries import admin as admin_queries
from bx_sch_4_nbs.database.queries import changes
from bx_sch_4_nbs.database.queries.reports import keeps_deposit
from bx_sch_4_nbs.database.types import AppointmentStatus, CancellationReason, Service, UserRole
from bx_sch_4_nbs.helpers.authentication import create_access_token
from bx_sch_4_nbs.helpers.common import utc_now
from bx_sch_4_nbs.helpers.security import encrypt_email, encrypt_phone, hash_email, hash_phone
from bx_sch_4_nbs.main import app

connection = engine.connect()
transaction = connection.begin()
session = Session(bind=connection, join_transaction_mode="create_savepoint")


def override_session():
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise


app.dependency_overrides[get_session] = override_session
client = TestClient(app, raise_server_exceptions=False)


def check(label: str, ok: bool, detail: object = "") -> None:
    print("OK    " if ok else "ERRO  ", label, detail if not ok else "")


admin = session.exec(select(User).where(User.role == UserRole.SUPER_ADMIN)).first()
rita = User(
    name="Rita",
    last_name="Tardia",
    instagram="rita.tardia",
    email_encrypted=encrypt_email("rita@tardia.com"),
    email_hash=hash_email("rita@tardia.com"),
    phone_encrypted=encrypt_phone("+351913000777"),
    phone_hash=hash_phone("+351913000777"),
    is_active=True,
    email_verified=True,
)
session.add(rita)
policy = session.exec(select(Policy)).first()
session.flush()
assert admin is not None and rita.id is not None and policy is not None and policy.id is not None
ADMIN = {"Authorization": f"Bearer {create_access_token(admin)}"}
RITA = {"Authorization": f"Bearer {create_access_token(rita)}"}
RITA_ID, POLICY_ID = rita.id, policy.id
now = utc_now()
# Saved now: an answer with an error (409) rolls back whatever was not committed yet.
session.commit()


def make(hours: float, deposit_paid: bool = True) -> int:
    appointment = Appointment(
        user_id=RITA_ID,
        scheduled_at=now + timedelta(hours=hours),
        status=AppointmentStatus.CONFIRMED if deposit_paid else AppointmentStatus.SCHEDULED,
        service=Service.REMOVAL,
        estimated_price=Decimal(10),
        policy_id=POLICY_ID,
        policies_accepted_at=now,
        deposit_paid_at=now - timedelta(days=3) if deposit_paid else None,
    )
    session.add(appointment)
    session.flush()
    assert appointment.id is not None
    appointment_id = appointment.id
    session.commit()
    return appointment_id


def allow(appointment_id: int, allowed: bool, headers: dict[str, str] = ADMIN):
    return client.put(
        f"/v1/admin/appointments/{appointment_id}/late-cancellation-refund",
        json={"allowed": allowed},
        headers=headers,
    )


def cancel(appointment_id: int, accept_deposit_loss: bool = False):
    return client.post(
        f"/v1/appointments/{appointment_id}/cancel",
        json={"accept_deposit_loss": accept_deposit_loss},
        headers=RITA,
    )


# --- without the permission: the usual rule (less than 48h, the deposit is lost) ---
plain = make(hours=10)
response = cancel(plain)
check("tarde, sem permissao: pede accept_deposit_loss (409)", response.status_code == 409, response.json())

# --- with the permission ---
allowed = make(hours=10)
response = allow(allowed, True, headers=RITA)
check("a cliente nao pode dar a permissao a si mesma (403)", response.status_code in (401, 403), response.status_code)

response = allow(allowed, True)
check(
    "admin da a permissao (200, late_cancellation_refund true)",
    response.status_code == 200 and response.json()["detail"]["late_cancellation_refund"] is True,
    response.json(),
)

response = client.get("/v1/appointments", headers=RITA)
listed = response.json().get("detail", []) if response.status_code == 200 else []
mine = [item for item in listed if item.get("id") == allowed]
check(
    "a cliente ve a permissao na marcacao",
    len(mine) == 1 and mine[0].get("late_cancellation_refund") is True,
    response.json(),
)

response = cancel(allowed)
detail = response.json().get("detail", {})
check(
    "tarde, com permissao: cancela sem aceitar perda (200, reembolso devido)",
    response.status_code == 200 and detail.get("deposit_refund_due") is True,
    response.json(),
)

appointment = session.get(Appointment, allowed)
assert appointment is not None
session.refresh(appointment)
check(
    "o motivo continua a ser 'menos de 48h' (o historico nao mente)",
    appointment.cancellation_reason == CancellationReason.CLIENT_LATE,
    appointment.cancellation_reason,
)
check("relatorios: o sinal nao fica com o estudio", not keeps_deposit(appointment))
check(
    "aparece nos reembolsos por fazer",
    any(row.id == allowed for row, _ in admin_queries.refunds_due(session)),
)

response = client.post(f"/v1/admin/appointments/{allowed}/refund", headers=ADMIN)
check(
    "admin marca o reembolso como feito (200)",
    response.status_code == 200 and response.json()["detail"]["refund_due"] is False,
    response.json(),
)

response = allow(allowed, False)
check("mudar a permissao depois de cancelada (409)", response.status_code == 409, response.status_code)

# --- the permission taken back before cancelling ---
taken_back = make(hours=10)
allow(taken_back, True)
response = allow(taken_back, False)
check(
    "admin retira a permissao (200, false)",
    response.status_code == 200 and response.json()["detail"]["late_cancellation_refund"] is False,
    response.json(),
)
response = cancel(taken_back)
check("permissao retirada: volta a pedir accept_deposit_loss (409)", response.status_code == 409, response.json())

# --- the permission belongs to the appointment: it stays when the date changes ---
moved = make(hours=10)
allow(moved, True)
appointment = session.get(Appointment, moved)
assert appointment is not None
changes.move_appointment(session, appointment, now + timedelta(days=700), attendance_confirmed_at=None)
session.commit()
check("mudar a data: a permissao continua ligada", appointment.late_cancellation_refund is True)

# --- without a paid deposit: cancels, nothing to refund ---
unpaid = make(hours=10, deposit_paid=False)
allow(unpaid, True)
response = cancel(unpaid)
check(
    "com permissao e sem sinal pago: cancela, sem reembolso (200)",
    response.status_code == 200 and response.json()["detail"]["deposit_refund_due"] is False,
    response.json(),
)

response = allow(999999, True)
check("marcacao que nao existe (404)", response.status_code == 404, response.status_code)

transaction.rollback()
connection.close()
