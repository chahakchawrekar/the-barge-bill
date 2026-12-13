"""Ascension §§2.2 A2–A3. Allocate tonnage independently of monthly prices."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import tomllib

from barge.money import to_cents

raw = (Path(__file__).resolve().parents[3] / "config/clients.toml").read_bytes()
config = tomllib.loads(raw.decode())
VERSION = config["version"]
SOURCE = config["source"]
DIGEST = sha256(raw).hexdigest()
MARKUP = Decimal(config["sabine"]["markup"])
terms = config["ascension"]
NOTICE_DAYS = terms["notice_days"]
START = terms["cap_start"]
LIMIT = Decimal(terms["cap_tons"])
BASE = Decimal(terms["base_usd_per_gallon"])
BAND = Decimal(terms["band"])
FACTOR = Decimal(terms["gallons_per_ton"])
ZERO = Decimal(0)
if (
    not all(x.is_finite() and x > 0 for x in (MARKUP, LIMIT, BASE, BAND, FACTOR))
    or BAND >= 1
    or type(NOTICE_DAYS) is not int
    or NOTICE_DAYS < 0
    or type(START) is not date
):
    raise ValueError("Invalid client terms")
LOW = BASE * (1 - BAND)
HIGH = BASE * (1 + BAND)


@dataclass(frozen=True)
class Freight:
    line_id: str
    issued: date
    number: str
    ordinal: int
    tons: Decimal | None

    @property
    def month(self):
        return self.issued.isoformat()[:7]


@dataclass(frozen=True)
class Allocation:
    freight: Freight
    before: Decimal | None
    used: Decimal | None
    after: Decimal | None


def allocate(rows):
    """Balances are tons remaining. Unknown earlier quantities block dependent rows."""
    left = LIMIT
    seen = set()
    records = []
    for f in sorted(rows, key=lambda r: (r.issued, r.number, r.ordinal, r.line_id)):
        if f.line_id in seen:
            raise ValueError("Duplicate cap contribution")
        seen.add(f.line_id)
        if f.tons is not None and (not f.tons.is_finite() or f.tons < 0):
            raise ValueError("Invalid billed tons")
        before = left
        if f.issued < START or left == 0 or f.tons == 0:
            used = ZERO
        elif left is None or f.tons is None:
            used = left = None
        else:
            used = min(left, f.tons)
            left -= used
        records.append(Allocation(f, before, used, left))
    return tuple(records)


def adjustment(tons, price):
    if not tons.is_finite() or tons < 0 or not price.is_finite() or price <= 0:
        raise ValueError("Invalid fuel inputs")
    delta = price - min(HIGH, max(LOW, price))
    return to_cents(tons * FACTOR * delta)
