"""Contract adjustments from one vendor run. All monetary outputs are signed cents."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from hashlib import sha256
import re

from barge.ingest.workbooks import Notice
from barge.money import rounded
from barge.reconcile.identity import SABINE, ASCENSION, TENSAS, Entry, JOBS as CONTRACT_JOBS, DOCKS
from barge.reconcile.problems import key
from barge.rules.cap import (
    Freight,
    Allocation,
    allocate,
    adjustment,
    MARKUP,
    NOTICE_DAYS,
    VERSION,
    DIGEST,
    SOURCE,
    LOW,
    HIGH,
    FACTOR,
    LIMIT,
    START,
    ZERO,
)
from barge.rules.eia import Index, Missing

JOBS = (SABINE, ASCENSION, TENSAS)


@dataclass(frozen=True)
class Evidence:
    status: str
    release: date | None
    notice: Notice | None = None
    days: int | None = None
    early: tuple[Notice, ...] = ()
    candidates: tuple[Notice, ...] = ()


def notice_test(barge, release, notices):
    if release is None:
        return Evidence("Review", None)
    candidates = tuple(
        sorted(
            (n for n in notices if key(n.barge) == key(barge) and n.released == release),
            key=lambda n: (n.sent or date.max, n.source),
        )
    )
    early = tuple(n for n in candidates if n.sent and n.sent < release)
    for n in candidates:
        if not n.sent or n.sent < release:
            continue
        if not re.search(r"\b(letter|e-?mail|written|fax)\b", n.channel, re.I):
            continue
        days = (n.sent - release).days
        return Evidence(
            "Timely" if days <= NOTICE_DAYS else "Late", release, n, days, early, candidates
        )
    if early:
        return Evidence(
            "Review", release, early[0], (early[0].sent - release).days, early, candidates
        )
    return Evidence(
        "Review" if any(n.sent for n in candidates) else "Missing", release, candidates=candidates
    )


def markup(values):
    """Round once after adding all signed cost cents in this category."""
    return int(rounded(Decimal(sum(values)) * (1 + MARKUP) / 100) * 100)


@dataclass(frozen=True)
class ClientLine:
    line_id: str
    job: str | None
    month: str
    kind: str
    cost: int | None
    category: str
    rule: str
    reason: str
    amount: int | None
    held: int = 0
    notice: Evidence | None = None


@dataclass(frozen=True)
class Month:
    job: str
    month: str
    idle: int | None
    fuel: int | None
    freight: int | None
    held: int
    tons: Decimal | None
    used: Decimal | None
    index: Index | Missing | None
    idle_residual: int | None
    fuel_residual: int | None
    reasons: tuple[str, ...]

    @property
    def total(self):
        if self.idle is not None and self.fuel is not None:
            return self.idle + self.fuel

    @property
    def ready(self):
        if self.total is not None:
            return self.total - self.held


@dataclass(frozen=True)
class Recovery:
    vendor_revision: str
    revision: str
    lines: tuple[ClientLine, ...]
    cap: tuple[Allocation, ...]
    months: tuple[Month, ...]
    missing: tuple[Entry, ...]
    partial: bool
    version: str = VERSION
    policy_hash: str = DIGEST
    source: str = SOURCE

    def month(self, job, month):
        return next(m for m in self.months if (m.job, m.month) == (job, month))


def _line(r, trip, notices_available, ambiguous):
    kind = r.line.kind
    cost = r.economic

    def result(category, rule, reason, amount, held=0, notice=None):
        return ClientLine(
            r.line.id, r.job, r.month, kind, cost, category, rule, reason, amount, held, notice
        )

    if r.memo:
        return result("excluded", "V6", r.reason + " · Applied through the target only", 0)
    if r.duplicate_of:
        return result("excluded", "V6", r.reason, 0)
    if r.job == TENSAS:
        return result("excluded", "T1", "Lump sum includes all barge costs", 0)
    idle = kind in ("demurrage", "storage")
    if r.job == SABINE:
        if kind == "freight":
            return result(
                "freight", "S3", "Potential base freight at cost, scope unconfirmed", cost
            )
        reason = "Verified cost plus monthly markup" if cost is not None else r.reason
        amount = markup([cost]) if cost is not None else None
        return result(
            "idle" if idle else "fuel", "S1" if idle else "S2", reason, amount, markup([r.held])
        )
    if r.job != ASCENSION:
        return result("unknown", "V7", "Unresolved client assignment", None)
    if not idle:
        if kind == "freight":
            return result("tons", "A2", "Billed tons only, fixed freight price", 0)
        return result("excluded", "A3", "Monthly index replaces vendor fuel pass-through", 0)
    if not notices_available or ambiguous:
        reason = "Ambiguous trip release" if ambiguous else "Notice register unavailable"
        return result("idle", "A1", reason, None if cost != 0 else 0)
    proof = notice_test(r.line.barge, trip.release if trip else None, trip.notices if trip else ())
    reason = {
        "Timely": "Written notice within the calendar-day window",
        "Late": "Written notice outside the window",
        "Missing": "No notice for this release",
        "Review": "Unverified release or written notice",
    }[proof.status]
    if proof.days is not None:
        reason += f" · day {proof.days}"
    if trip and trip.csv_release:
        reason += " · Unique release from notice register"
    if proof.early:
        reason += " · Review pre-release evidence"
    if proof.status == "Timely":
        if r.held:
            reason += " · Provisional placement pending terminal evidence"
        return result("idle", "A1", reason, cost, r.held, proof)
    return result(
        "idle", "A1", reason, None if proof.status == "Review" and cost != 0 else 0, notice=proof
    )


def _category(lines, category):
    rows = [r for r in lines if r.category == category]
    if any(r.amount is None for r in rows):
        return None, None
    subtotal = sum(r.amount for r in rows)
    total = (
        markup(r.cost for r in rows)
        if rows and rows[0].job == SABINE and category != "freight"
        else subtotal
    )
    return total, total - subtotal


def _tons(values):
    return None if any(v is None for v in values) else sum(values, ZERO)


def _month(job, month, lines, cap, book):
    idle, ir = _category(lines, "idle")
    fuel, fr = _category(lines, "fuel")
    freight, _ = _category(lines, "freight")
    held = sum(r.held for r in lines)
    reasons = []
    tons = used = ZERO
    index = None
    if job == ASCENSION:
        allocations = [a for a in cap if a.freight.month == month]
        tons = _tons([a.freight.tons for a in allocations])
        used = _tons([a.used for a in allocations])
        if used is None:
            fuel = None
            reasons.append("Unresolved freight tonnage affects this cap allocation")
        elif used:
            index = book.get_eia_monthly_index(month)
            if isinstance(index, Missing):
                fuel = None
                reasons.append(index.reason)
            else:
                fuel = adjustment(used, index.value)
                reasons.append(
                    f"{used} eligible tons × {FACTOR} · index {index.value} · band {LOW} to {HIGH}"
                )
        else:
            reasons.append("No eligible tons in this invoice month")
        if fuel is None:
            fr = None
        reasons.extend(dict.fromkeys(r.reason for r in lines if r.category == "idle"))
    elif job == SABINE:
        reasons.append(
            f"Idle and fuel at cost plus {MARKUP:.0%} by category. Potential freight separate."
        )
    else:
        reasons.append("Lump sum. No adjustment.")
    if held:
        reasons.append(f"Provisional storage included · {Decimal(held)/100:,.2f} USD held")
    return Month(job, month, idle, fuel, freight, held, tons, used, index, ir, fr, tuple(reasons))


def _freight(run, report):
    for r in run.rows:
        if r.line.kind != "freight" or r.duplicate_of:
            continue
        if r.job == ASCENSION:
            yield Freight(r.line.id, r.issued, r.number, r.line.ordinal, r.check.tons)
    # Conflicting PDFs and AP-only hints can block an allocation, never add tons.
    # For inconsistent dates use the earliest possible qualifying invoice date.
    for e in report.entries:
        if e.doc and e.job:
            continue
        dates = [
            d.invoice_date
            for d in e.versions
            if d.kind == "freight"
            and (
                CONTRACT_JOBS.get(d.contract) == ASCENSION
                or any(DOCKS[ASCENSION] in line.destination.casefold() for line in d.lines)
            )
        ]
        hints = [
            a
            for p in e.postings
            for a in p.rows
            if a.job in (None, ASCENSION) and re.search(r"\b(freight|frt)\b", a.description, re.I)
        ]
        dates.extend(a.issued for a in hints)
        eligible = [d for d in dates if d >= START]
        if eligible:
            yield Freight(f"pending:{e.vendor}:{e.number}", min(eligible), e.number, 0, None)


def recover(run, report, book, *, notices_available=True):
    """Rebuild all months. Preserve unpriced evidence separately from genuine zeroes."""
    if {r.line.id for r in run.rows} != {
        line.id for e in report.entries if e.doc for line in e.doc.lines
    } or run.missing != tuple(e for e in report.entries if e.status == "missing"):
        raise ValueError("Settlement and trip evidence have different source rows")
    trips = {t.line_id: t for t in report.trips}
    # Barge and date alone cannot disambiguate different destination events.
    releases = {}
    for r in run.rows:
        if r.line.kind == "demurrage" and r.job == ASCENSION and not r.duplicate_of:
            releases.setdefault((key(r.line.barge), r.line.destination_released.date()), set()).add(
                r.line.id
            )

    def ambiguous(trip):
        return trip and len(releases.get((key(trip.barge), trip.release), ())) > 1

    lines = tuple(
        _line(r, trips.get(r.line.id), notices_available, ambiguous(trips.get(r.line.id)))
        for r in run.rows
    )
    cap = allocate(_freight(run, report))
    periods = sorted(
        {r.month for r in lines}
        | {e.issued.isoformat()[:7] for e in run.missing}
        | {a.freight.month for a in cap}
    )
    months = tuple(
        _month(job, p, [r for r in lines if r.job == job and r.month == p], cap, book)
        for job in JOBS
        for p in periods
    )
    if sum((a.used or ZERO) for a in cap) > LIMIT or any(
        r.held < 0 or r.held > (r.amount or 0) for r in lines
    ):
        raise ValueError("Client billing violates cap or hold balance")
    partial = run.partial or any(m.total is None or m.freight is None for m in months)
    revision = sha256(repr((run.revision, DIGEST, lines, cap, months)).encode()).hexdigest()
    return Recovery(run.revision, revision, lines, cap, months, run.missing, partial)
