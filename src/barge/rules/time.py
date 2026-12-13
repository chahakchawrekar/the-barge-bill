"""Vendor wall-clock units. Each end restarts the day boundary, never the allowance."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import tomllib
from barge.money import to_cents

RAW = (Path(__file__).resolve().parents[3] / "config/holidays.toml").read_bytes()
CONFIG = tomllib.loads(RAW.decode())
DIGEST = sha256(RAW).hexdigest()
ALLOWANCE = CONFIG["allowance"]
DEMURRAGE = Decimal(CONFIG["demurrage_usd_per_day"])
STORAGE = Decimal(CONFIG["storage_usd_per_day"])
HOLIDAYS = {int(k): frozenset(v) for k, v in CONFIG["holidays"].items()}
if (
    type(ALLOWANCE) is not int
    or ALLOWANCE < 0
    or any(
        not n.is_finite() or n <= 0 or n != n.quantize(Decimal(".01")) for n in (DEMURRAGE, STORAGE)
    )
    or any(d.year != y for y, dates in HOLIDAYS.items() for d in dates)
):
    raise ValueError("Invalid idle policy")

DAY = timedelta(days=1)


class CalendarMissing(ValueError):
    pass


@dataclass(frozen=True)
class Unit:
    phase: str
    start: datetime
    end: datetime
    before: int | None
    after: int | None
    holiday: bool | None
    cents: int

    @property
    def reason(self):
        if self.before is None:
            return "Storage"
        if not self.before:
            return "Paid holiday" if self.holiday else "Paid"
        return "Holiday · allowance unchanged" if self.holiday else "Free day"


@dataclass(frozen=True)
class Clock:
    units: tuple[Unit, ...]

    @property
    def days(self):
        return len(self.units)

    @property
    def paid(self):
        return sum(u.cents > 0 for u in self.units)

    @property
    def cents(self):
        return sum(u.cents for u in self.units)


def _units(start, end):
    if start.tzinfo or end.tzinfo or end < start:
        raise ValueError("Expected ordered local placement and release times")
    while start < end:
        stop = start + min(DAY, end - start)
        yield start, stop
        start = stop


def storage(start, end):
    return Clock(
        tuple(
            Unit("Fleet", s, e, None, None, None, to_cents(STORAGE)) for s, e in _units(start, end)
        )
    )


def demurrage(origin_in, origin_out, dock_in, dock_out):
    if origin_out > dock_in:
        raise ValueError("Destination placement precedes origin release")
    remaining = ALLOWANCE
    ledger = []
    for phase, start, end in (
        ("Origin", origin_in, origin_out),
        ("Destination", dock_in, dock_out),
    ):
        for s, e in _units(start, end):
            if s.year not in HOLIDAYS:
                raise CalendarMissing(f"No verified holiday calendar for {s.year}")
            holiday = s.date() in HOLIDAYS[s.year]
            before = remaining
            if before and not holiday:
                remaining -= 1
            ledger.append(
                Unit(phase, s, e, before, remaining, holiday, 0 if before else to_cents(DEMURRAGE))
            )
    return Clock(tuple(ledger))
