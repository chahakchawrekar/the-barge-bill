from datetime import datetime, timedelta
import pytest
from barge.rules.time import demurrage, storage, CalendarMissing

START = datetime(2026, 1, 1, 7)
DAY = timedelta(days=1)
MIN = timedelta(minutes=1)


@pytest.mark.parametrize("elapsed,days", [(0, 0), (1, 1), (1440, 1), (1441, 2)])
def test_storage_units(elapsed, days):
    clock = storage(START, START + elapsed * MIN)
    assert clock.days == days and clock.cents == days * 40000
    assert len(clock.units) == days


def test_endpoints():
    dest = START + 30 * DAY
    for extra, expected in [(0 * MIN, 0), (MIN, 30000)]:
        result = demurrage(START, START + 4 * DAY, dest, dest + 4 * DAY + extra)
        assert result.cents == expected
        assert [u.before for u in result.units[:8]] == list(range(8, 0, -1))
    assert demurrage(START, START + MIN, dest, dest + MIN).days == 2
    assert demurrage(START, START, dest, dest).days == 0
    assert demurrage(START, START + 8 * DAY, dest, dest + MIN).cents == 30000
    with pytest.raises(ValueError):
        storage(dest, START)
    with pytest.raises(ValueError):
        demurrage(START, dest, dest - MIN, dest)
    with pytest.raises(ValueError):
        demurrage(START, START - MIN, dest, dest)
    with pytest.raises(ValueError):
        demurrage(START, START, dest, dest - MIN)


@pytest.mark.parametrize(
    "holiday", [datetime(2026, 5, 25, 7), datetime(2026, 7, 4, 7), datetime(2026, 9, 7, 7)]
)
def test_holiday(holiday):
    first = demurrage(holiday, holiday + MIN, holiday + DAY, holiday + 9 * DAY)
    assert first.units[0].before == first.units[0].after == 8
    assert first.units[0].holiday and first.cents == 0
    last = demurrage(holiday - 10 * DAY, holiday - 2 * DAY, holiday, holiday + MIN)
    assert last.units[-1].holiday and last.units[-1].cents == 30000
    assert last.cents == 30000 and storage(holiday, holiday + MIN).cents == 40000
    midnight = holiday.replace(hour=0)
    overlap = demurrage(midnight - MIN, midnight + MIN, holiday + DAY, holiday + 9 * DAY)
    assert overlap.cents == 30000


def test_calendar_and_sunday():
    sunday = datetime(2026, 1, 4)
    assert demurrage(sunday, sunday + MIN, sunday + DAY, sunday + 9 * DAY).cents == 30000
    future = datetime(2027, 1, 1)
    with pytest.raises(CalendarMissing):
        demurrage(START, START + MIN, future, future + MIN)
    assert storage(future, future + MIN).cents == 40000
