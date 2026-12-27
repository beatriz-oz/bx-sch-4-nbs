"""The appointments of a period as an Excel file (GET /admin/appointments/export)."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from io import BytesIO
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from openpyxl import load_workbook
from openpyxl.worksheet.worksheet import Worksheet
from sqlmodel import Session

from bx_sch_4_nbs.config import settings
from bx_sch_4_nbs.database.models import Appointment, User
from bx_sch_4_nbs.database.types import AppointmentStatus, CancellationReason
from bx_sch_4_nbs.helpers.common import to_studio_time
from bx_sch_4_nbs.helpers.export import MONTHS, months_between, received
from tests.helpers import Headers, MakeAppointment, first_sheet

URL = "/v1/admin/appointments/export"
type Period = dict[str, Any]


@pytest.fixture
def period(now: datetime) -> Period:
    """The last 3 months."""
    today = to_studio_time(now).date()
    return {"start_date": today - timedelta(days=95), "end_date": today}


@pytest.fixture(autouse=True)
def history(ana: User, now: datetime, make_appointment: MakeAppointment) -> list[Appointment]:
    """One appointment of each status, in different months; one more is outside the period."""
    paid = now - timedelta(days=100)
    make_appointment(ana, now - timedelta(days=120), status=AppointmentStatus.COMPLETED, final_price=Decimal(99))
    return [
        make_appointment(
            ana, now - timedelta(days=80), status=AppointmentStatus.COMPLETED, final_price=Decimal("52.50")
        ),
        make_appointment(ana, now - timedelta(days=50), status=AppointmentStatus.COMPLETED, final_price=Decimal(40)),
        make_appointment(ana, now - timedelta(days=40), status=AppointmentStatus.NO_SHOW, deposit_paid_at=paid),
        make_appointment(
            ana,
            now - timedelta(days=30),
            status=AppointmentStatus.CANCELLED,
            deposit_paid_at=paid,
            cancellation_reason=CancellationReason.CLIENT_LATE,
        ),
        make_appointment(ana, now - timedelta(days=20), status=AppointmentStatus.CONFIRMED, deposit_paid_at=paid),
        make_appointment(ana, now - timedelta(days=10)),
    ]


def export(client: TestClient, headers: Headers, params: Period, **more: Any) -> Response:
    response = client.get(URL, headers=headers, params={**params, **more})
    assert response.status_code == 200, response.text
    return response


def header_of(sheet: Worksheet) -> list[Any]:
    return [cell.value for cell in sheet[1]]


def rows_of(sheet: Worksheet) -> list[dict[str, Any]]:
    """The appointments of a sheet (without the header and the total), by column name."""
    header = header_of(sheet)
    rows = sheet.iter_rows(min_row=2, values_only=True)
    return [dict(zip(header, row, strict=True)) for row in rows if isinstance(row[0], date)]


def total_of(sheet: Worksheet) -> dict[str, Any]:
    [total] = [row for row in sheet.iter_rows(values_only=True) if row[0] == "Total"]
    return dict(zip(header_of(sheet), total, strict=True))


def test_access(client: TestClient, ana_auth: Headers, period: Period) -> None:
    assert client.get(URL, params=period).status_code == 401
    assert client.get(URL, headers=ana_auth, params=period).status_code == 403


@pytest.mark.parametrize(
    ("start", "end"),
    [("2026-03-01", "2026-02-01"), ("2026-01-01", "2028-06-01")],
    ids=["end before start", "more than 2 years"],
)
def test_invalid_periods(client: TestClient, admin_auth: Headers, start: str, end: str) -> None:
    params = {"start_date": start, "end_date": end}
    assert client.get(URL, headers=admin_auth, params=params).status_code == 422


def test_an_excel_file_with_a_clear_name(client: TestClient, admin_auth: Headers, period: Period) -> None:
    headers = export(client, admin_auth, period).headers
    assert headers["content-type"].startswith("application/vnd.openxmlformats")
    name = f"marcacoes_{period['start_date']}_{period['end_date']}.xlsx"
    assert f'filename="{name}"' in headers["content-disposition"]


def test_one_row_per_appointment_with_real_types(
    client: TestClient, admin_auth: Headers, period: Period, history: list[Appointment]
) -> None:
    sheet = first_sheet(export(client, admin_auth, period))
    assert header_of(sheet)[:3] == ["Data", "Hora", "Cliente"]
    assert sheet.freeze_panes == "A2"
    rows = rows_of(sheet)
    assert len(rows) == len(history)
    assert isinstance(rows[0]["Hora"], time)
    assert isinstance(rows[0]["Preço estimado"], int | float)
    assert [row["Estado"] for row in rows] == ["Concluída", "Concluída", "Faltou", "Cancelada", "Confirmada", "Marcada"]


def test_received_is_the_final_prices_plus_the_kept_deposits(
    client: TestClient, admin_auth: Headers, period: Period, history: list[Appointment]
) -> None:
    sheet = first_sheet(export(client, admin_auth, period))
    in_file = sum(Decimal(str(row["Recebido"])) for row in rows_of(sheet))
    assert in_file == Decimal("92.50") + 2 * settings.deposit_amount
    assert in_file == sum(received(appointment, settings.deposit_amount) for appointment in history)
    assert str(total_of(sheet)["Recebido"]).startswith("=SUM(")


def test_the_extra_charms_have_a_column(
    client: TestClient, session: Session, admin_auth: Headers, period: Period, history: list[Appointment]
) -> None:
    history[0].extra_charms = 4
    session.add(history[0])
    session.commit()
    rows = rows_of(first_sheet(export(client, admin_auth, period)))
    assert [row["Charms extra"] for row in rows] == [4, None, None, None, None, None]


def test_in_english(client: TestClient, admin_auth: Headers, period: Period) -> None:
    response = export(client, admin_auth, period, language="en")
    assert header_of(first_sheet(response))[:3] == ["Date", "Time", "Client"]
    assert "appointments_" in response.headers["content-disposition"]


def test_an_empty_period_is_still_a_valid_file(client: TestClient, admin_auth: Headers) -> None:
    sheet = first_sheet(export(client, admin_auth, {"start_date": "2099-01-01", "end_date": "2099-01-31"}))
    assert rows_of(sheet) == []
    assert sheet.max_row <= 3


def test_one_sheet_per_month(
    client: TestClient, admin_auth: Headers, period: Period, history: list[Appointment]
) -> None:
    book = load_workbook(BytesIO(export(client, admin_auth, period, by_month=True).content))
    months = months_between(period["start_date"], period["end_date"])
    assert book.sheetnames == [f"{MONTHS['pt'][month - 1]} {year}" for year, month in months]

    in_sheets = 0
    for sheet, month in zip(book.worksheets, months, strict=True):
        assert header_of(sheet)[:3] == ["Data", "Hora", "Cliente"]
        assert total_of(sheet)
        rows = rows_of(sheet)
        assert all((row["Data"].year, row["Data"].month) == month for row in rows)
        in_sheets += len(rows)
    assert in_sheets == len(history)


def test_empty_months_still_get_their_sheet(client: TestClient, admin_auth: Headers) -> None:
    params = {"start_date": "2099-01-15", "end_date": "2099-03-02"}
    response = export(client, admin_auth, params, by_month=True, language="en")
    assert load_workbook(BytesIO(response.content)).sheetnames == ["January 2099", "February 2099", "March 2099"]


def test_months_across_a_new_year() -> None:
    assert months_between(date(2026, 11, 20), date(2027, 1, 5)) == [(2026, 11), (2026, 12), (2027, 1)]
