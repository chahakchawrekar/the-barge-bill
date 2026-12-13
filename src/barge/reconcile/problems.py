from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256


@dataclass(frozen=True, order=True)
class Problem:
    code: str
    number: str
    detail: str
    action: str
    sources: tuple[str, ...]
    domain: str = "Accounting"
    severity: str = "Review"
    line_ids: tuple[str, ...] = ()

    @property
    def id(self):
        return sha256(repr(self).encode()).hexdigest()


def money(value):
    return f"{Decimal(value)/100:,.2f}" if value is not None else "unresolved"


def key(text):
    return " ".join(text.upper().split())


def pdf_ref(doc, line=None):
    if line:
        return f"{doc.filename} p{line.source.page} row {line.source.row}"
    return f"{doc.filename} p{doc.total_source.page} row {doc.total_source.row}"


def tracker_problems(data, entries, sabine):
    by_ref = {key(e.number): e for e in entries if e.doc and e.job == sabine}
    covered = {month for month, *_ in data.summaries}
    seen = Counter(key(t.number) for t in data.tracker)
    for t in data.tracker:
        ref = key(t.number)
        entry = by_ref.get(ref)
        sources = (t.source,) + ((pdf_ref(entry.doc),) if entry else ())

        def issue(code, detail, action):
            return Problem(code, t.number, detail, action, sources, "PM tracker")

        if seen[ref] > 1:
            yield issue(
                "pm_duplicate",
                "Repeated tracker reference",
                "Check the duplicate before using this log.",
            )
        if t.category == "demurrage" and (
            (entry and entry.doc.kind == "storage") or "storage" in t.notes.lower()
        ):
            yield issue(
                "pm_category",
                "Storage recorded as demurrage",
                "Separate storage from demurrage in the log.",
            )
        if not entry:
            yield issue(
                "pm_unsupported",
                f"No verified Sabine PDF for {money(t.amount)}",
                "Check job and obtain the original. Do not use the tracker as a replacement.",
            )
            continue
        doc = entry.doc
        if doc.invoice_date != t.issued:
            yield issue("pm_date", "Tracker date differs from PDF", "Use the printed invoice date.")
        printed = (
            sum(r.billed_cents for r in doc.lines if r.kind == "fuel")
            if doc.kind == "freight"
            else doc.total_cents
        )
        if t.amount != printed:
            yield issue(
                "pm_amount",
                f"Log {money(t.amount)}, PDF {money(printed)}. Difference {money(t.amount-printed)}",
                "Check the source lines and correct the log.",
            )
    for ref, e in by_ref.items():
        if ref not in seen and e.doc.invoice_date.isoformat()[:7] in covered:
            yield Problem(
                "pm_omission",
                e.number,
                "Missing from monthly tracker",
                "Add the supported idle charge, credit or fuel component.",
                (pdf_ref(e.doc),),
                "PM tracker",
            )
    for month, idle, fuel, total, source in data.summaries:
        monthly = [t for t in data.tracker if t.issued.isoformat()[:7] == month]
        groups = tuple(
            sum(t.amount for t in monthly if t.category == kind) for kind in ("demurrage", "fuel")
        )
        if groups != (idle, fuel) or total != idle + fuel:
            yield Problem(
                "pm_summary",
                month,
                "Summary does not match tracker detail",
                "Recheck the monthly subtotals.",
                (source, *sorted(t.source for t in monthly)),
                "PM tracker",
            )
