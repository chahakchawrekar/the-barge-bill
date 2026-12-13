from datetime import date, timedelta
from decimal import Decimal as D
import pytest
from barge.ingest.workbooks import Notice
from barge.rules.clients import notice_test, markup
from barge.rules.cap import Freight, allocate, adjustment

RELEASE = date(2026, 7, 3)


def sent(days, release=RELEASE, channel="Letter"):
    return Notice("B1", release, release + timedelta(days=days), channel, str(days))


@pytest.mark.parametrize("days,status", [(-1, "Review"), (0, "Timely"), (7, "Timely"), (8, "Late")])
def test_calendar_days(days, status):
    result = notice_test("B1", RELEASE, [sent(days)])
    assert result.status == status and result.days == days


def test_trip_and_written_evidence():
    assert notice_test("B1", RELEASE, []).status == "Missing"
    assert notice_test("B1", None, [sent(1)]).status == "Review"
    assert notice_test("B2", RELEASE, [sent(3)]).status == "Missing"
    assert notice_test("B1", RELEASE, [sent(3, RELEASE + timedelta(days=1))]).status == "Missing"
    assert notice_test("B1", RELEASE, [sent(2, channel="phone")]).status != "Timely"
    result = notice_test("B1", RELEASE, [sent(9), sent(-1), sent(3), sent(2)])
    assert result.days == 2 and result.status == "Timely" and result.early
    assert result.notice.source == "2"


def test_monthly_rounding():
    assert markup([10000]) == 11000 and markup([5000]) == 5500
    assert markup([5, 5]) == 11 and markup([5]) == 6
    assert markup([]) == 0


@pytest.mark.parametrize(
    "price,cents", [("4.654", -16), ("4.655", 0), ("4.900", 0), ("5.145", 0), ("5.146", 16)]
)
def test_band(price, cents):
    assert adjustment(D("100"), D(price)) == cents


def row(key, month, tons, year=2026):
    return Freight(key, date(year, month, 1), key, 1, None if tons is None else D(tons))


def test_backfill_partial_and_no_reset():
    later = row("late", 9, "30")
    assert allocate([later])[0].used == 30
    a, b, c, d = allocate(
        [later, row("may", 5, "1000"), row("early", 6, "39990"), row("next", 1, "500", 2027)]
    )
    assert a.used == 0 and b.used == 39990 and c.before == 10 and c.used == 10 and c.after == 0
    assert d.before == d.used == d.after == 0
    assert allocate([later])[0].used == 30


def test_unknown_quantity():
    a, b = allocate([row("first", 6, None), row("next", 7, "100")])
    assert a.used is None and b.before is None and b.used is None
    assert allocate([row("first", 6, "40000"), row("next", 7, None)])[1].used == 0
    with pytest.raises(ValueError):
        allocate([row("bad", 6, "-1")])


def test_missing_notification_date():
    result = notice_test("B1", RELEASE, [Notice("B1", RELEASE, None, "Letter", "unknown")])
    assert result.status == "Missing"
