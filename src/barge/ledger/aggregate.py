"""Build one validated, immutable ledger from reconciled evidence for every consumer."""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from types import MappingProxyType as freeze
from typing import Mapping

from barge.ledger.run import VERSION, Run, Decision, build_run
from barge.ledger.trace import Metric, Node, leaves, pennies, total, verify
from barge.policy import POLICY
from barge.reconcile.identity import Report, SABINE, ASCENSION, TENSAS
from barge.reconcile.problems import Problem
from barge.rules import time, cap
from barge.rules.clients import JOBS, Recovery, recover
from barge.rules.eia import PARSER, Index
from barge.rules.vendor import assess, assess_idle

VENDOR = "face unknown billed gross correction principal pending unverified held economic open payable clear bridge".split()
COUNTS = "invoice_count pdf_count unknown_count dispute_count open_count resolved_count line_count".split()
EXTRA = "ap posting_count allocation_count duplicate_postings posting_change price_excess idle_excess idle_hold".split()
CLIENT = "idle fuel total held ready freight tons used".split()


@dataclass(frozen=True)
class Coverage:
    partial: bool
    empty: bool
    missing: int
    held: int
    unresolved: int
    unverified: int
    pending: int


@dataclass(frozen=True)
class Ledger:
    revision: str
    versions: tuple[str, ...]
    report: Report
    vendor: Run
    clients: Recovery
    coverage: Coverage
    problems: tuple[Problem, ...]
    nodes: Mapping[Metric, Node]
    decisions: Mapping[str, Decision]
    cap: Mapping[str, cap.Allocation]
    by_invoice: Mapping
    by_line: Mapping
    by_month: Mapping
    by_problem: Mapping

    def trace(self, name, month="", job=""):
        return self.nodes[Metric(name, month, job)]

    def resolve(self, key, revision):
        if self.revision != revision:
            raise ValueError("Stale ledger revision")
        return self.nodes[key]

    def leaves(self, node):
        return leaves(self.nodes, node)


def _unit(name):
    if name.endswith("_count"):
        return "count"
    if name in ("client_tons", "client_used"):
        return "tons"
    return "cents"


class _Builder:
    def __init__(self, revision, periods):
        self.revision = revision
        self.periods = periods
        self.nodes = {}
        self.groups = defaultdict(lambda: defaultdict(list))
        self.details = {}

    def add(self, k, value, reason, source=None, refs=(), rule="", exact=None):
        if k in self.nodes:
            raise ValueError("Duplicate metric contribution")
        self.nodes[k] = Node(
            k,
            self.revision,
            _unit(k.name),
            value,
            (),
            reason,
            source,
            tuple(refs),
            exact=exact,
            rule=rule,
        )
        self.groups[Metric(k.name, k.month, k.job)][k.invoice].append(k)

    def parent(self, k, children, reason, residual=0):
        if k in self.nodes:
            raise ValueError("Duplicate aggregate")
        unit = _unit(k.name)
        value = total((self.nodes[c].value for c in children), unit)
        self.nodes[k] = Node(
            k, self.revision, unit, value, tuple(children), reason, residual=residual
        )
        return k

    def period(self, name, month, job=""):
        k = Metric(name, month, job)
        children = []
        for invoice, keys in sorted(self.groups[k].items()):
            children.append(
                self.parent(Metric(name, month, job, invoice), keys, "Sum of invoice contributions")
            )
        reason, residual = self.details.get(
            k,
            (f"{name} · {month} · " + ("Sum by invoice" if children else "No matching records"), 0),
        )
        return self.parent(k, children, reason, residual)

    def finish(self):
        for name in VENDOR + COUNTS + EXTRA:
            self.parent(
                Metric(name),
                [self.period(name, m) for m in self.periods],
                f"{name} · all invoice months",
            )
        for field in CLIENT + ["blocked_idle"]:
            name = "client_" + field
            cells = {(p, j): self.period(name, p, j) for p in self.periods for j in JOBS}
            for p in self.periods:
                self.parent(Metric(name, p), [cells[p, j] for j in JOBS], "All jobs for this month")
            jobs = [
                self.parent(
                    Metric(name, "", j), [cells[p, j] for p in self.periods], f"{j} · all months"
                )
                for j in JOBS
            ]
            self.parent(Metric(name), jobs, f"{name} · all jobs")
        verify(self.nodes, self.revision)


def _vendor(b, report, run):
    seen = set()
    for r in run.rows:
        line = r.line.id
        unknown = r.expected is None and not r.memo
        unpriced = r.face if unknown else 0
        payable = r.face - r.open - unpriced + r.pending
        values = dict(
            face=r.face,
            billed=r.face,
            payable=payable,
            clear=payable - r.held,
            economic=r.economic or 0,
            bridge=payable - (r.economic or 0),
            line_count=1,
        )
        if not r.memo:
            if r.check.excess_cents:
                values[
                    "price_excess" if r.line.kind in ("freight", "fuel") else "idle_excess"
                ] = r.check.excess_cents
            if getattr(r.check, "hold_cents", 0):
                values["idle_hold"] = r.check.hold_cents
        if unknown:
            values["unverified"] = unpriced
        if r.gross:
            values["gross"] = r.gross
        if r.held:
            values["held"] = r.held
        if r.pending:
            values["pending"] = r.pending
        if not r.memo:
            if r.correction:
                values["correction"] = r.correction
            if r.principal:
                values["principal"] = r.principal
        if r.open:
            values.update(open=r.open, open_count=1)
            if r.number not in seen:
                values["dispute_count"] = 1
                seen.add(r.number)
        if r.status == "Resolved":
            values["resolved_count"] = 1
        for name, value in values.items():
            b.add(
                Metric(name, r.month, "", r.number, line),
                value,
                r.reason,
                r.source,
                rule="V6" if r.memo or r.duplicate_of else "V7",
            )
    for e in report.entries:
        if not e.issued:
            continue
        period = e.issued.isoformat()[:7]
        if e.doc:
            for name in ("pdf_count", "invoice_count"):
                b.add(
                    Metric(name, period, "", e.number, token=e.doc.document_id),
                    1,
                    "One canonical vendor document",
                    e.doc.total_source,
                    rule="Identity",
                )
        elif e.status == "missing":
            refs = [a.source for p in e.postings for a in p.rows]
            refs.extend(
                f"{l.mapping.source} · {l.mapping.filename} · {l.status} · owner {l.owner or 'unverified'}"
                for l in report.links
                if l.number == e.number
            )
            for name in ("unknown", "billed", "unknown_count", "invoice_count"):
                b.add(
                    Metric(name, period, "", e.number, token=e.vendor),
                    1 if name.endswith("_count") else e.amount,
                    "No matching PDF. AP exposure only, excluded from payment and recovery.",
                    refs=refs,
                    rule="B4",
                )


def _client(b, run, result):
    rows = {r.line.id: r for r in run.rows}
    decisions = {r.line_id: r for r in result.lines}
    for m in result.months:
        job, p = m.job, m.month
        lines = [r for r in result.lines if r.job == job and r.month == p]
        money = defaultdict(dict)
        info = {}
        for c in lines:
            r = rows[c.line_id]
            refs = tuple(n.source for n in c.notice.candidates) if c.notice else ()
            info[c.line_id] = (r.number, r.source, refs, c.reason, c.rule)
            if c.category in ("idle", "fuel", "freight"):
                amount = Decimal(c.amount) if c.amount is not None else None
                if job == SABINE and c.category != "freight" and c.cost is not None:
                    amount = Decimal(c.cost) * (1 + cap.MARKUP)
                money[c.category][c.line_id] = amount
            elif job == TENSAS or r.duplicate_of or r.memo:
                bucket = {"fuel": "fuel", "freight": "freight"}.get(c.kind, "idle")
                money[bucket][c.line_id] = Decimal(0)
            elif job == ASCENSION and c.kind == "fuel":
                money["fuel"][c.line_id] = Decimal(0)
            if c.kind in ("storage", "demurrage") and c.cost and c.amount == 0:
                money["blocked_idle"][c.line_id] = Decimal(c.cost)
            if c.held:
                money["held"][c.line_id] = Decimal(c.held)
        if job == ASCENSION:
            for a in result.cap:
                f = a.freight
                if f.month != p:
                    continue
                if f.line_id not in rows:
                    e = next(e for e in b.report.entries if e.number == f.number)
                    info[f.line_id] = (
                        f.number,
                        None,
                        tuple(x.source for post in e.postings for x in post.rows)
                        + tuple(d.filename for d in e.versions),
                        "Pending verified freight tons",
                        "A2",
                    )
                number, source, refs, reason, rule = info[f.line_id]
                reason += f" · remaining {a.before} − used {a.used} = {a.after}"
                for name, value in (("tons", f.tons), ("used", a.used)):
                    b.add(
                        Metric("client_" + name, p, job, number, f.line_id),
                        value,
                        reason,
                        source,
                        refs,
                        "A2",
                    )
                exact = None
                if m.fuel is not None:
                    exact = Decimal(0)
                    if a.used:
                        price = m.index.value
                        exact = (
                            a.used * cap.FACTOR * (price - min(cap.HIGH, max(cap.LOW, price))) * 100
                        )
                if isinstance(m.index, Index):
                    refs += (m.index.snapshot_id,)
                info[f.line_id] = (number, source, refs, reason + " · " + m.reasons[0], "A3")
                money["fuel"][f.line_id] = exact
        allocated = {}
        for category in ("idle", "fuel", "freight", "held", "blocked_idle"):
            exact = money[category]
            amounts = pennies({k: v for k, v in exact.items() if v is not None})
            allocated[category] = {k: amounts.get(k) for k in exact}
        combined = {**allocated["idle"], **allocated["fuel"]}
        allocated["total"] = combined
        allocated["ready"] = {
            k: v - allocated["held"].get(k, 0) if v is not None else None
            for k, v in combined.items()
        }
        for category, items in allocated.items():
            for line, value in items.items():
                number, source, refs, reason, rule = info[line]
                b.add(
                    Metric("client_" + category, p, job, number, line),
                    value,
                    reason,
                    source,
                    refs,
                    rule,
                    money[category].get(line),
                )
        for field in CLIENT:
            residual = getattr(m, field + "_residual", 0)
            if field == "fuel" and job == ASCENSION and m.fuel is not None:
                residual = m.fuel - sum(
                    int(x.to_integral_value(rounding=ROUND_HALF_UP)) for x in money[field].values()
                )
            b.details[Metric("client_" + field, p, job)] = (
                f"{job} · {p} · {field} · " + " · ".join(m.reasons),
                residual,
            )


def _index(nodes, problems):
    invoices, lines, months, issues = defaultdict(list), defaultdict(list), defaultdict(list), {}
    for k in nodes:
        if k.invoice:
            invoices[k.invoice].append(k)
        if k.line:
            lines[k.line].append(k)
        if k.month:
            months[k.month].append(k)
    for p in problems:
        keys = [Metric("problem_count", token=p.id)]
        keys.extend(k for i in p.line_ids for k in lines[i])
        keys.extend(k for num in p.number.split(", ") for k in invoices.get(num, ()))
        issues[p.id] = tuple(dict.fromkeys(keys))
    return tuple(
        freeze({k: tuple(v) for k, v in index.items()})
        for index in (invoices, lines, months, issues)
    )


def aggregate(report, book, *, partial=False, notices_available=True):
    """Produce all decisions and traces together. No externally supplied cached decisions."""
    checks = [c for e in report.entries if e.doc for c in assess(e.doc, book)]
    vendor = build_run(report, {c.line_id: c for c in [*checks, *assess_idle(report)]}, partial)
    result = recover(vendor, report, book, notices_available=notices_available)
    _validate_inputs(report, vendor, result)
    versions = (
        "trace-v1",
        VERSION,
        POLICY.version,
        POLICY.digest,
        time.CONFIG["version"],
        time.DIGEST,
        cap.VERSION,
        cap.DIGEST,
        PARSER,
    )
    revision = sha256(
        repr((versions, result.revision, report, notices_available)).encode()
    ).hexdigest()
    periods = sorted(
        {m.month for m in result.months}
        | {p.rows[0].issued.isoformat()[:7] for p in report.postings}
    )
    b = _Builder(revision, periods)
    b.report = report
    _accounting(b, report)
    _vendor(b, report, vendor)
    _client(b, vendor, result)
    problems = tuple({p.id: p for p in report.problems + vendor.problems}.values())
    for p in problems:
        b.add(Metric("problem_count", token=p.id), 1, p.detail, refs=p.sources, rule=p.code)
    b.parent(
        Metric("problem_count"),
        [Metric("problem_count", token=p.id) for p in problems],
        "Distinct findings",
    )
    b.finish()
    for name, value in (
        ("ap", report.ap_cents),
        ("posting_change", report.correction_cents),
        ("duplicate_postings", report.duplicate_cents),
    ):
        if b.nodes[Metric(name)].value != value:
            raise ValueError("AP trace does not reconcile")
    for m in (*vendor.months, vendor.total):
        for name in VENDOR:
            if b.nodes[Metric(name, "" if m.period == "Total" else m.period)].value != getattr(
                m, name
            ):
                raise ValueError(f"Vendor reconciliation failed for {m.period} {name}")
    for m in result.months:
        for field in CLIENT:
            if b.nodes[Metric("client_" + field, m.month, m.job)].value != getattr(m, field):
                raise ValueError(f"Recovery reconciliation failed for {m.month} {m.job} {field}")
    coverage = Coverage(
        result.partial,
        not report.entries,
        len(vendor.missing),
        vendor.total.held,
        report.unresolved,
        vendor.total.unverified,
        vendor.total.pending,
    )
    return Ledger(
        revision,
        versions,
        report,
        vendor,
        result,
        coverage,
        problems,
        freeze(b.nodes),
        freeze({r.line.id: r for r in vendor.rows}),
        freeze({a.freight.line_id: a for a in result.cap}),
        *_index(b.nodes, problems),
    )


def _accounting(b, report):
    for post in report.postings:
        first = post.rows[0]
        month = first.issued.isoformat()[:7]
        refs = tuple(a.source for a in post.rows)

        def entry(name, value, token, sources):
            b.add(
                Metric(name, month, "", first.number, token=token),
                value,
                "One signed posting per transaction",
                refs=sources,
                rule="AP",
            )

        entry("posting_count", 1, first.source, refs)
        if post.amount is not None:
            entry("ap", post.amount, first.source, refs)
        for row in post.rows:
            entry("allocation_count", 1, row.source, (row.source,))
    for e in report.entries:
        if e.amount is None:
            continue
        posts = [p for p in e.postings if p.amount is not None]
        for post in posts[1:]:
            b.add(
                Metric(
                    "duplicate_postings",
                    e.issued.isoformat()[:7],
                    "",
                    e.number,
                    token=post.rows[0].source,
                ),
                post.amount,
                "Repeated AP posting, not a vendor dispute",
                refs=[r.source for r in post.rows],
                rule="AP",
            )
        change = e.amount - (posts[0].amount if posts else 0)
        if change:
            b.add(
                Metric("posting_change", e.issued.isoformat()[:7], "", e.number, token=e.vendor),
                change,
                "Difference between canonical invoice and first posting",
                e.doc.total_source if e.doc else None,
                tuple(a.source for p in posts for a in p.rows),
                "AP",
            )


def _validate_inputs(report, run, result):
    """Verify source identity, rate vintage and cumulative ton conservation before publication."""
    docs = {line.id: e.doc for e in report.entries if e.doc for line in e.doc.lines}
    for r in run.rows:
        doc = docs[r.line.id]
        if (
            r.source.digest != doc.document_id
            or r.source.page < 1
            or r.source.row < 1
            or not r.source.text
        ):
            raise ValueError("Invalid invoice evidence")
        if r.line.kind == "fuel" and isinstance(r.check.index, Index):
            price = r.check.index
            route = POLICY.route(r.line.origin, r.line.destination, doc.contract)
            if not route or price.month != r.line.load.isoformat()[:7]:
                raise ValueError("Wrong fuel source period or route")
            expected = (max(Decimal(0), price.value - POLICY.base) * route.factor).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            if expected != r.check.rate:
                raise ValueError("Fuel rate does not match the contract evidence")
    left = Decimal(cap.terms["cap_tons"])
    for a in result.cap:
        if a.before != left:
            raise ValueError("Cap history discontinuity")
        if a.used is not None:
            if a.used < 0 or (a.freight.tons is not None and a.used > a.freight.tons):
                raise ValueError("Invalid ton allocation")
            if left is not None:
                left -= a.used
        else:
            left = None
        if a.after != left or (left is not None and left < 0):
            raise ValueError("Cap overrun")
    for m in result.months:
        if m.index and m.index.month != m.month:
            raise ValueError("Wrong client index period")
