"""Vendor V1 and V2. Contract comparisons before credits and settlement."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from barge.models import Invoice, FreightLine, FuelLine, SourceReference
from barge.models import DemurrageLine, StorageLine
from barge.policy import normalized
from barge.rules.time import (
    Clock,
    CONFIG,
    DIGEST,
    ALLOWANCE,
    DEMURRAGE,
    STORAGE,
    demurrage,
    storage,
)
from barge.money import rounded, to_cents
from barge.policy import POLICY, Policy
from barge.rules.eia import Index, IndexBook, Missing


def freight_tons(actual: Decimal, policy=POLICY) -> Decimal:
    if not isinstance(actual, Decimal) or not actual.is_finite() or actual <= 0:
        raise ValueError("A positive actual tonnage is required")
    return max(policy.minimum, actual)


def fuel_rate(index: Decimal, factor: Decimal, policy=POLICY) -> Decimal:
    if not index.is_finite() or index <= 0 or not factor.is_finite() or factor <= 0:
        raise ValueError("Invalid fuel inputs")
    return rounded(max(Decimal(0), index - policy.base) * factor)


def extension(tons, rate):
    return to_cents(tons * rate)


@dataclass(frozen=True)
class PriceCheck:
    number: str
    invoice_date: date
    line_id: str
    ordinal: int
    source: SourceReference
    kind: str
    rule: str
    policy_version: str
    policy_hash: str
    barge: str
    load: date
    freight_id: str
    actual: Decimal
    printed_tons: Decimal
    printed_rate: Decimal
    requested_cents: int
    tons: Decimal | None
    rate: Decimal | None
    index: Index | Missing | None
    expected_cents: int | None
    payable_cents: int | None
    excess_cents: int | None
    status: Literal["Accept", "Review", "Dispute", "Unknown"]
    flags: tuple[str, ...]
    calculation: str


def assess(invoice: Invoice, book: IndexBook, policy: Policy = POLICY) -> tuple[PriceCheck, ...]:
    if invoice.kind != "freight":
        return ()
    freight = {r.id: r for r in invoice.lines if isinstance(r, FreightLine)}
    checks = []
    for line in invoice.lines:
        fuel = isinstance(line, FuelLine)
        parent_id = line.freight_id if fuel else line.id
        parent = freight.get(parent_id)
        base = dict(
            number=invoice.number,
            invoice_date=invoice.invoice_date,
            line_id=line.id,
            ordinal=line.ordinal,
            source=line.source,
            kind=line.kind,
            rule="V2" if fuel else "V1",
            policy_version=policy.version,
            policy_hash=policy.digest,
            barge=line.barge,
            load=line.load,
            freight_id=parent_id,
            actual=line.actual_tons,
            printed_tons=line.billed_tons,
            printed_rate=line.rate,
            requested_cents=line.billed_cents,
        )

        def hold(reason, index=None, tons=None):
            return PriceCheck(
                **base,
                tons=tons,
                rate=None,
                index=index,
                expected_cents=None,
                payable_cents=None,
                excess_cents=None,
                status="Unknown",
                flags=("missing_evidence",),
                calculation=reason,
            )

        if parent is None or (
            parent.barge,
            parent.load,
            parent.origin,
            parent.destination,
            parent.actual_tons,
        ) != (line.barge, line.load, line.origin, line.destination, line.actual_tons):
            checks.append(hold("Freight and fuel evidence is missing or inconsistent."))
            continue
        route = policy.route(parent.origin, parent.destination, invoice.contract)
        if route is None:
            checks.append(hold("No unique contracted route for the origin, dock and contract."))
            continue
        tons = freight_tons(parent.actual_tons, policy)
        idx = None
        rate = route.rate
        evidence = f"{route.origin} → {route.dock}. Max of {parent.actual_tons:,} and {policy.minimum:,} tons = {tons:,}. "
        if fuel:
            idx = book.get_eia_monthly_index(parent.load.isoformat()[:7])
            if isinstance(idx, Missing):
                checks.append(hold(evidence + idx.month + " · " + idx.reason, idx, tons))
                continue
            rate = fuel_rate(idx.value, route.factor, policy)
            evidence += (
                f"{idx.month} load · max(0, {idx.value} − {policy.base}) × {route.factor} "
                f"= {max(Decimal(0),idx.value-policy.base)*route.factor} → {rate:.2f} per ton. "
            )
        expected = extension(tons, rate)
        delta = line.billed_cents - expected
        flags = []
        if line.billed_tons != tons:
            flags.append("tons")
        if line.rate != rate:
            flags.append("rate")
        if extension(line.billed_tons, line.rate) != line.billed_cents:
            flags.append("extension")
        if delta:
            flags.append("overbilling" if delta > 0 else "underbilling")
        status = "Dispute" if delta > 0 else "Review" if flags else "Accept"
        checks.append(
            PriceCheck(
                **base,
                tons=tons,
                rate=rate,
                index=idx,
                expected_cents=expected,
                payable_cents=min(expected, line.billed_cents),
                excess_cents=max(0, delta),
                status=status,
                flags=tuple(flags),
                calculation=evidence + f"{tons:,} × {rate:.2f} = {Decimal(expected)/100:,.2f} USD.",
            )
        )
    return tuple(checks)


@dataclass(frozen=True)
class IdleCheck:
    number: str
    line: DemurrageLine | StorageLine
    clock: Clock | None
    placement: DemurrageLine | None
    alternative: Clock | None
    flags: tuple[str, ...]
    policy_version: str = CONFIG["version"]
    policy_hash: str = DIGEST

    @property
    def line_id(self):
        return self.line.id

    @property
    def barge(self):
        return self.line.barge

    @property
    def kind(self):
        return self.line.kind

    @property
    def source(self):
        return self.line.source

    @property
    def ordinal(self):
        return self.line.ordinal

    @property
    def requested_cents(self):
        return self.line.billed_cents

    @property
    def expected_cents(self):
        return self.clock.cents if self.clock else None

    @property
    def payable_cents(self):
        return min(self.requested_cents, self.expected_cents) if self.clock else None

    @property
    def excess_cents(self):
        return self.requested_cents - self.payable_cents if self.clock else None

    @property
    def hold_cents(self):
        return self.payable_cents if self.alternative else 0

    @property
    def status(self):
        if not self.clock:
            return "Unknown"
        if self.alternative:
            return "Hold"
        if self.excess_cents:
            return "Dispute"
        return "Review" if self.flags else "Accept"


def _idle(doc, line, placement):
    flags = []
    alt = None
    try:
        if isinstance(line, DemurrageLine):
            if POLICY.route(line.origin, line.destination, doc.contract) is None:
                raise ValueError("Unverified route or contract")
            clock = demurrage(
                line.origin_placed,
                line.origin_released,
                line.destination_placed,
                line.destination_released,
            )
            origin = sum(u.phase == "Origin" for u in clock.units)
            free = ALLOWANCE + sum(u.holiday and u.before > 0 for u in clock.units)
            fields = {
                "origin_days": origin,
                "destination_days": clock.days - origin,
                "total_days": clock.days,
                "free_days": free,
                "net_days": clock.paid,
            }
            rate = DEMURRAGE
            printed = line.net_days
        else:
            if not any(
                r.contract == doc.contract and normalized(line.destination) in r.docks
                for r in POLICY.routes
            ):
                raise ValueError("Unverified storage dock or contract")
            clock = storage(line.fleet_in, line.fleet_out)
            fields = {"days": clock.days}
            rate = STORAGE
            printed = line.days
            if placement and placement.destination_placed != line.fleet_out:
                alt = storage(line.fleet_in, placement.destination_placed)
                flags.append("Conflicting placement")
    except ValueError as exc:
        return IdleCheck(doc.number, line, None, placement, None, (str(exc),))
    flags.extend(k.replace("_", " ") for k, v in fields.items() if getattr(line, k) != v)
    if line.rate != rate:
        flags.append("rate")
    if extension(printed, line.rate) != line.billed_cents:
        flags.append("extension")
    if line.billed_cents != clock.cents:
        flags.append("overbilling" if line.billed_cents > clock.cents else "underbilling")
    return IdleCheck(doc.number, line, clock, placement, alt, tuple(flags))


def assess_idle(report) -> tuple[IdleCheck, ...]:
    """Use canonical documents and M3 trip links. Keep repeated services for settlement."""
    rows = [
        (e.doc, line)
        for e in report.entries
        if e.doc
        for line in e.doc.lines
        if isinstance(line, (DemurrageLine, StorageLine))
    ]
    ends = {line.id: line for _, line in rows if isinstance(line, DemurrageLine)}
    placements = {
        trip.line_id: ends[trip.placement_line]
        for trip in report.trips
        if trip.placement_line in ends
    }
    return tuple(_idle(doc, line, placements.get(line.id)) for doc, line in rows)
