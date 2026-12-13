"""Immutable vendor settlement. Separate signed posting and corrected service amounts."""
from dataclasses import dataclass, replace
from datetime import date
from hashlib import sha256
from barge.models import Line
from barge.rules.vendor import assess, assess_idle, PriceCheck, IdleCheck
from barge.reconcile.credits import allocate, Balance
from barge.reconcile.identity import Entry, Report
from barge.reconcile.problems import key, Problem, pdf_ref
from barge.reconcile.trips import signature, period

VERSION = "settlement-v1"


@dataclass(frozen=True)
class Decision:
    number: str
    issued: date
    job: str | None
    line: Line
    check: PriceCheck | IdleCheck | None
    expected: int | None
    reason: str
    duplicate_of: str | None = None
    target: str | None = None
    correction: int = 0
    principal: int = 0
    pending: int = 0
    reserve: int = 0

    @property
    def source(self):
        return self.line.source

    @property
    def month(self):
        return self.issued.isoformat()[:7]

    @property
    def face(self):
        return self.line.billed_cents

    @property
    def memo(self):
        return self.line.kind == "credit"

    @property
    def gross(self):
        return (
            max(0, self.face - self.expected) if not self.memo and self.expected is not None else 0
        )

    @property
    def open(self):
        return 0 if self.memo else self.gross - self.correction

    @property
    def economic(self):
        if self.memo:
            return 0
        if self.expected is None:
            return None
        return min(self.face, self.expected) - self.principal

    @property
    def held(self):
        return min(self.reserve, self.economic or 0)

    @property
    def status(self):
        if self.memo:
            return "Pending" if self.pending else "Applied"
        if self.expected is None:
            return "Unknown"
        if self.open:
            return "Dispute"
        if self.gross:
            return "Resolved"
        if self.held:
            return "Hold"
        if self.duplicate_of:
            return "Repeat"
        return self.check.status


@dataclass(frozen=True)
class Totals:
    period: str
    face: int
    unknown: int
    gross: int
    correction: int
    principal: int
    pending: int
    unverified: int
    held: int
    economic: int

    @property
    def billed(self):
        return self.face + self.unknown

    @property
    def open(self):
        return self.gross - self.correction

    @property
    def payable(self):
        return self.face - self.open - self.unverified + self.pending

    @property
    def clear(self):
        return self.payable - self.held

    @property
    def bridge(self):
        return self.payable - self.economic


@dataclass(frozen=True)
class Run:
    revision: str
    rows: tuple[Decision, ...]
    missing: tuple[Entry, ...]
    months: tuple[Totals, ...]
    total: Totals
    partial: bool
    problems: tuple[Problem, ...]

    @property
    def disputes(self):
        return tuple(r for r in self.rows if r.open)

    @property
    def resolved(self):
        return tuple(r for r in self.rows if r.status == "Resolved")


def _sum(period, rows, missing):
    return Totals(
        period,
        sum(r.face for r in rows),
        sum(e.amount for e in missing),
        sum(r.gross for r in rows),
        sum(r.correction for r in rows if not r.memo),
        sum(r.principal for r in rows if not r.memo),
        sum(r.pending for r in rows),
        sum(r.face for r in rows if r.expected is None and not r.memo),
        sum(r.held for r in rows),
        sum(r.economic or 0 for r in rows),
    )


def settle(report: Report, book):
    checks = [c for e in report.entries if e.doc for c in assess(e.doc, book)]
    return build_run(report, {c.line_id: c for c in [*checks, *assess_idle(report)]})


def build_run(report, checks, partial=False):
    """Rebuild from canonical source evidence. Memo order is independent of upload order."""
    items = sorted(
        ((e, line) for e in report.entries if e.doc for line in e.doc.lines),
        key=lambda pair: (pair[0].issued, pair[0].vendor, pair[0].number, pair[1].ordinal),
    )
    order = [line.id for _, line in items]
    if len(set(order)) != len(order):
        raise ValueError("Repeated source line identifier")
    rows = {}
    first = {}
    balances = {}
    targets = dict(report.credit_links)
    vendors = {line.id: key(e.vendor) for e, line in items}
    # A fuel row may precede its freight row in print. Link parents first,
    # then restore the original document order for display and export.
    for e, line in sorted(items, key=lambda pair: pair[1].kind == "fuel"):
        if line.kind == "credit":
            continue
        check = checks[line.id]
        expected = check.expected_cents if e.job else None
        reason = (", ".join(check.flags) or "Matches contract") if e.job else "Unverified job"
        if expected is None and isinstance(check, PriceCheck):
            reason = check.calculation
        duplicate = None
        if line.kind == "fuel":
            parent = rows[line.freight_id]
            duplicate = first.get(("fuel", parent.duplicate_of))
            first["fuel", line.freight_id] = line.id
        elif e.job and None not in period(line):
            service = (vendors[line.id], e.job, key(line.barge), line.kind, signature(line))
            duplicate = first.get(service)
            if not duplicate and expected is not None:
                first[service] = line.id
        if duplicate:
            original = rows[duplicate]
            expected = 0
            reason = f"Repeated {line.kind} from {original.number} row {original.line.ordinal}. Original service retained."
        row = Decision(
            e.number,
            e.issued,
            e.job,
            line,
            check,
            expected,
            reason,
            duplicate,
            reserve=getattr(check, "hold_cents", 0),
        )
        rows[line.id] = row
        if expected is not None:
            balances[line.id] = Balance(row.gross, row.economic)
    for e, line in items:
        if line.kind != "credit":
            continue
        target = targets.get(line.id)
        if target and vendors[target] != vendors[line.id]:
            target = None
        result = allocate(balances.get(target), line.billed_cents)
        if result.remaining is not None:
            balances[target] = result.remaining
            old = rows[target]
            rows[target] = replace(
                old,
                correction=old.correction + result.correction,
                principal=old.principal + result.principal,
            )
            reason = f"Applied to {old.number} row {old.line.ordinal} ({old.month})"
            if result.pending:
                reason += ". Remainder exceeds target balance"
        else:
            reason = f"Pending verified service for {line.reference}"
        rows[line.id] = Decision(
            e.number,
            e.issued,
            e.job,
            line,
            None,
            line.billed_cents + result.pending if result.remaining is not None else None,
            reason,
            target=target,
            correction=result.correction,
            principal=result.principal,
            pending=result.pending,
        )
    records = tuple(rows[i] for i in order)
    missing = tuple(e for e in report.entries if e.status == "missing")
    periods = sorted({r.month for r in records} | {e.issued.isoformat()[:7] for e in missing})
    months = tuple(
        _sum(
            p,
            [r for r in records if r.month == p],
            [e for e in missing if e.issued.isoformat()[:7] == p],
        )
        for p in periods
    )
    total = _sum("Total", records, missing)
    if (
        total.face != report.pdf_cents
        or total.billed != report.billed_cents
        or total.bridge
        or sum(m.payable for m in months) != total.payable
        or total.open != sum(r.open for r in records)
        or total.correction + total.principal + total.pending
        != -sum(r.face for r in records if r.memo)
        or any(r.open < 0 or (r.economic or 0) < r.held for r in records)
    ):
        raise ValueError("Settlement does not reconcile to source documents")
    incomplete = bool(
        partial or report.unresolved or total.pending or any(r.expected is None for r in records)
    )
    digest = sha256(
        repr((VERSION, records, missing, incomplete, report.problems)).encode()
    ).hexdigest()
    issues = tuple(_issues(records, {line.id: e.doc for e, line in items}))
    return Run(digest, records, missing, months, total, incomplete, issues)


def _issues(records, docs):
    """V5 billing groups are review hints. V6 settlement explains the repeat."""
    groups = {}
    for r in records:
        line = r.line
        source = pdf_ref(docs[line.id], line)
        if r.duplicate_of or (r.gross and r.correction) or r.pending:
            related = [x for x in records if x.line.id == r.duplicate_of or x.target == line.id]
            closed = r.status == "Resolved"
            yield Problem(
                "settled_repeat" if closed and r.duplicate_of else "credit_review",
                r.number,
                f"{line.barge or line.kind} · {r.status} · {r.reason}",
                "Verify posting. No further deduction."
                if closed
                else "Review the remaining balance.",
                (source, *(pdf_ref(docs[x.line.id], x.line) for x in related)),
                "Vendor settlement",
                "Info" if closed else "Review",
                (line.id, *(x.line.id for x in related)),
            )
        if r.memo or r.duplicate_of or not r.job or r.expected is None or line.kind == "fuel":
            continue
        if line.kind == "freight":
            group = (line.load.isoformat(), *signature(line)[:2])
        else:
            end = line.destination_released if line.kind == "demurrage" else line.fleet_out
            group = (end.strftime("%Y-%m"),)
        groups.setdefault((key(docs[line.id].vendor), r.job, line.kind, group), []).append(r)
    for (_, job, kind, group), items in sorted(groups.items()):
        references = sorted({r.number for r in items})
        if len(references) > 1:
            yield Problem(
                "billing_group",
                ", ".join(references),
                f"{job} · {kind} · {' · '.join(group)}",
                "Verify the load group or monthly billing split. Distinct services remain included.",
                tuple(pdf_ref(docs[r.line.id], r.line) for r in items),
                "Vendor settlement",
                "Review",
                tuple(r.line.id for r in items),
            )
