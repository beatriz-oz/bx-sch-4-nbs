"""Clients book at least 24 hours before."""

from datetime import datetime

import pytest
from sqlmodel import Session

from bx_sch_4_nbs.database.models import PublishedMonth
from bx_sch_4_nbs.database.queries.availability import available_slots

# Tuesday 5 March 2030, 11:00. Before summer time: Lisbon = UTC.
NOW = datetime(2030, 3, 5, 11)


@pytest.mark.parametrize(
    ("slot", "now", "available"),
    [
        pytest.param(datetime(2030, 3, 5, 14), NOW, False, id="in 3h"),
        pytest.param(datetime(2030, 3, 5, 17), NOW, False, id="in 6h"),
        pytest.param(datetime(2030, 3, 6, 10), NOW, False, id="in 23h"),
        pytest.param(datetime(2030, 3, 6, 10), datetime(2030, 3, 5, 10), False, id="in exactly 24h"),
        pytest.param(datetime(2030, 3, 6, 14), NOW, True, id="in 27h"),
        pytest.param(datetime(2030, 3, 6, 17), NOW, True, id="in 30h"),
    ],
)
def test_the_next_24_hours_are_closed(session: Session, slot: datetime, now: datetime, available: bool) -> None:
    session.add(PublishedMonth(year=2030, month=3))
    session.commit()
    assert (slot in available_slots(session, 2030, 3, now=now)) is available
