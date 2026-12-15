"""
Checks for personal data (GDPR): a client deleting her account, and the retention periods.
Everything runs inside a transaction that is rolled back at the end: the database stays as it was.

    uv run --with httpx python -m bx_sch_4_nbs.scripts.try_privacy
"""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from bx_sch_4_nbs.database.helpers import engine, get_session
from bx_sch_4_nbs.database.models import (
    Appointment,
    BookedSlot,
    Policy,
    PreApprovedInstagram,
    User,
    UserProfile,
)
from bx_sch_4_nbs.database.queries.privacy import DELETED_NAME, apply_retention
from bx_sch_4_nbs.database.types import AppointmentStatus, Service, UserRole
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
policy = session.exec(select(Policy)).first()
assert admin is not None and policy is not None and policy.id is not None
POLICY = policy.id
now = utc_now()


def make_client(tag: str, created_at: datetime | None = None) -> User:
    email, phone = f"privacy-{tag}@example.com", f"+3519100{abs(hash(tag)) % 100000:05d}"
    user = User(
        name="Teste",
        last_name=tag,
        instagram=f"privacy_{tag}",
        email_encrypted=encrypt_email(email),
        email_hash=hash_email(email),
        phone_encrypted=encrypt_phone(phone),
        phone_hash=hash_phone(phone),
        role=UserRole.USER,
        password_hash="x",
        is_active=True,
        email_verified=True,
        wants_agenda_emails=True,
        studio_notes="pele sensivel",
        approved_at=now,
        created_at=created_at or now,
    )
    session.add(user)
    session.flush()
    assert user.id is not None
    session.add(PreApprovedInstagram(instagram=f"privacy_{tag}"))
    session.add(UserProfile(user_id=user.id, notes="perfil"))
    session.flush()
    return user


def make_appointment(user: User, when: datetime, status: AppointmentStatus, **fields: Any) -> Appointment:
    assert user.id is not None
    appointment = Appointment(
        user_id=user.id,
        scheduled_at=when,
        status=status,
        service=Service.MAINTENANCE,
        estimated_price=Decimal(38),
        final_price=Decimal(40) if status == AppointmentStatus.COMPLETED else None,
        policy_id=POLICY,
        notes="a minha nota",
        completion_notes="nota do estudio" if status == AppointmentStatus.COMPLETED else None,
        **fields,
    )
    session.add(appointment)
    session.flush()
    assert appointment.id is not None
    session.add(BookedSlot(slot_at=when, appointment_id=appointment.id))
    session.flush()
    return appointment


def headers(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user)}"}


# --- 1. A client with a past appointment deletes her account ---
past_client = make_client("past")
past = make_appointment(past_client, now - timedelta(days=40), AppointmentStatus.COMPLETED)
session.commit()
token = headers(past_client)

response = client.delete("/v1/auth/me", headers=token)
check("apagar a conta: 200", response.status_code == 200, response.text[:200])
session.expire_all()
erased = session.get(User, past_client.id)
check("a linha fica (tem marcacoes), anonima", erased is not None and erased.name == DELETED_NAME, erased)
assert erased is not None
check(
    "sem contactos, instagram, palavra-passe, notas",
    erased.instagram is None
    and erased.email_hash is None
    and erased.phone_hash is None
    and erased.password_hash is None
    and erased.studio_notes is None
    and erased.deleted_at is not None
    and not erased.is_active
    and not erased.wants_agenda_emails,
)
check(
    "instagram sai da lista pre-aprovada",
    session.exec(select(PreApprovedInstagram).where(PreApprovedInstagram.instagram == "privacy_past")).first() is None,
)
check("perfil apagado", session.get(UserProfile, past_client.id) is None)
kept = session.get(Appointment, past.id)
check(
    "a marcacao fica com o preco, sem as notas",
    kept is not None and kept.final_price == Decimal(40) and kept.notes is None and kept.completion_notes is None,
    kept,
)
check("a sessao antiga deixa de funcionar: 401", client.get("/v1/auth/me", headers=token).status_code == 401)

# --- 2. A client without appointments: the account goes entirely ---
new_client = make_client("new")
new_id = new_client.id
session.commit()
response = client.delete("/v1/auth/me", headers=headers(new_client))
session.expire_all()
check("sem marcacoes: a conta desaparece", response.status_code == 200 and session.get(User, new_id) is None)

# --- 3. With an appointment coming up: refused ---
busy_client = make_client("busy")
make_appointment(busy_client, now + timedelta(days=3), AppointmentStatus.CONFIRMED)
session.commit()
response = client.delete("/v1/auth/me", headers=headers(busy_client))
session.expire_all()
check("marcacao para vir: 409", response.status_code == 409, response.text[:200])
busy_after = session.get(User, busy_client.id)
check("e a conta fica como estava", busy_after is not None and busy_after.instagram == "privacy_busy")

# --- 4. The studio cannot delete its own account here ---
assert admin is not None
check("estudio: 409", client.delete("/v1/auth/me", headers=headers(admin)).status_code == 409)
check("sem login: 401", client.delete("/v1/auth/me").status_code == 401)

# --- 5. Retention ---
old_client = make_client("old", created_at=now - timedelta(days=4 * 365))
make_appointment(old_client, now - timedelta(days=3 * 365), AppointmentStatus.COMPLETED)
recent_client = make_client("recent", created_at=now - timedelta(days=4 * 365))
make_appointment(recent_client, now - timedelta(days=200), AppointmentStatus.COMPLETED)
idle_client = make_client("idle", created_at=now - timedelta(days=3 * 365))
idle_id = idle_client.id
ancient_client = make_client("ancient", created_at=now - timedelta(days=12 * 365))
ancient = make_appointment(ancient_client, now - timedelta(days=11 * 365), AppointmentStatus.COMPLETED)
ancient_id, ancient_client_id = ancient.id, ancient_client.id
session.commit()

accounts, records = apply_retention(session, now)
session.commit()
session.expire_all()
old_after = session.get(User, old_client.id)
check("2 anos sem marcacoes: anonimizada", old_after is not None and old_after.deleted_at is not None, old_after)
recent_after = session.get(User, recent_client.id)
check("marcacao ha 200 dias: fica", recent_after is not None and recent_after.deleted_at is None)
check("conta criada ha 3 anos, sem marcacoes: apagada", session.get(User, idle_id) is None)
check("marcacao com mais de 10 anos: apagada", session.get(Appointment, ancient_id) is None)
check("e a conta anonima que ficou sem marcacoes tambem", session.get(User, ancient_client_id) is None)
busy_after = session.get(User, busy_client.id)
check("a cliente com marcacao a vir nao e tocada", busy_after is not None and busy_after.deleted_at is None)
check("contagens", accounts >= 3 and records >= 1, (accounts, records))
again = apply_retention(session, now)
check("correr de novo nao apaga mais nada destes", again[1] == 0, again)

transaction.rollback()
connection.close()
