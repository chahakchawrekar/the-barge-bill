"""Rebuild accounting evidence from immutable inputs, independently of file order."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from barge.models import Invoice
from barge.policy import POLICY
from barge.ingest.workbooks import APRow, Inputs, Mapping, Notice
from barge.reconcile.problems import Problem, key, money, pdf_ref, tracker_problems
from barge.reconcile.trips import Trip, match_trips

# Contracts.pdf pp1–2, contract identifiers, destinations and client jobs only.
SABINE, ASCENSION, TENSAS = "3108.002", "3115.006", "3120.001"
JOBS = {r.contract: r.job for r in POLICY.routes}
DOCKS = {r.job: r.dock.casefold() for r in POLICY.routes}


@dataclass(frozen=True)
class Posting:
    rows: tuple[APRow, ...]
    amount: int | None
    valid_header: bool


@dataclass(frozen=True)
class Entry:
    number: str
    vendor: str
    status: str
    amount: int | None
    issued: date | None
    job: str | None
    doc: Invoice | None
    postings: tuple[Posting, ...]
    versions: tuple[Invoice, ...]


@dataclass(frozen=True)
class Link:
    mapping: Mapping
    number: str
    owner: str | None
    status: str
    digest: str | None


@dataclass(frozen=True)
class Report:
    entries: tuple[Entry, ...]
    postings: tuple[Posting, ...]
    links: tuple[Link, ...]
    problems: tuple[Problem, ...]
    trips: tuple[Trip, ...]
    unmatched: tuple[Notice, ...]
    credit_links: tuple[tuple[str, str], ...]
    ap_cents: int
    duplicate_cents: int
    correction_cents: int

    @property
    def unresolved(self):
        return sum(e.amount is None for e in self.entries)

    @property
    def unknown_cents(self):
        return sum(e.amount for e in self.entries if e.status == "missing")

    @property
    def pdf_cents(self):
        return sum(e.amount for e in self.entries if e.doc)

    @property
    def billed_cents(self):
        return self.unknown_cents + self.pdf_cents


def group_postings(rows, problems):
    groups = defaultdict(list)
    for r in rows:
        groups[r.company, r.period, r.transaction].append(r)
    for _, raw in sorted(groups.items()):
        group = tuple(sorted(raw, key=lambda r: (r.line, r.source)))
        first = group[0]
        headers = {
            (r.vendor, key(r.vendor_name), key(r.number), r.issued, r.total, r.attachment)
            for r in group
        }
        amount = first.total
        gross = sum(r.gross for r in group)
        distinct = len({r.line for r in group}) == len(group)
        sources = tuple(r.source for r in group)
        valid = len(headers) == 1
        if not valid:
            problems.append(
                Problem(
                    "header_conflict",
                    first.number,
                    "Posting headers disagree",
                    "Verify the original transaction before counting it.",
                    sources,
                    severity="Hold",
                )
            )
            amount = None
        elif amount is None and distinct:
            amount = gross
            problems.append(
                Problem(
                    "estimated_total",
                    first.number,
                    "Estimated from allocations",
                    "Confirm the missing invoice header.",
                    sources,
                )
            )
        if not distinct or (amount is not None and amount != gross):
            problems.append(
                Problem(
                    "allocation_error",
                    first.number,
                    "Duplicate allocation or split total mismatch",
                    "Check APLine and sum GrossAmt against one InvTotal.",
                    sources,
                )
            )
        yield Posting(group, amount, valid)


def signature(doc):
    # Omit presentation details and links derived from raw file hashes.
    lines = [
        r.model_dump(mode="json", exclude={"id", "source", "invoice_id", "freight_id"})
        for r in doc.lines
    ]
    return doc.contract, doc.invoice_date, doc.kind, doc.total_cents, lines


def resolve(identity, posts, versions, problems):
    vendor, number = identity
    refs = tuple(
        r.source for p in posts for r in p.rows if (key(r.vendor_name), key(r.number)) == identity
    )
    sources = refs + tuple(pdf_ref(d) for d in versions)
    common = dict(number=number, vendor=vendor, postings=posts, versions=versions)
    amounts = {p.amount for p in posts}
    dates = {p.rows[0].issued for p in posts}
    if len(posts) > 1:
        problems.append(
            Problem(
                "duplicate_posting",
                number,
                f"{len(posts)} AP postings for one reference",
                "Check payment history and reverse only confirmed duplicates.",
                refs,
            )
        )
    if versions and any(signature(d) != signature(versions[0]) for d in versions[1:]):
        problems.append(
            Problem(
                "version_conflict",
                number,
                "Different PDF contents share a reference",
                "Confirm the authoritative version. Never combine these copies.",
                sources,
                severity="Hold",
            )
        )
        return Entry(**common, status="conflict", amount=None, issued=None, job=None, doc=None)
    doc = versions[0] if versions else None
    job = JOBS.get(doc.contract) if doc else None
    if doc:
        if not posts:
            problems.append(
                Problem(
                    "unposted",
                    number,
                    "PDF without AP posting",
                    "Check for posting or accrual.",
                    sources,
                )
            )
        for p in posts:
            if p.amount is not None and p.amount != doc.total_cents:
                problems.append(
                    Problem(
                        "amount_mismatch",
                        number,
                        f"AP {money(p.amount)}, PDF {money(doc.total_cents)}. PDF minus AP {money(doc.total_cents-p.amount)}",
                        "Verify the posting and correct the ledger.",
                        tuple(r.source for r in p.rows) + (pdf_ref(doc),),
                    )
                )
        if dates - {doc.invoice_date}:
            problems.append(
                Problem(
                    "date_mismatch",
                    number,
                    "AP date differs from printed date",
                    "Verify the invoice date.",
                    sources,
                )
            )
        if not job or any(
            DOCKS[job] not in r.destination.casefold() for r in doc.lines if r.kind != "credit"
        ):
            problems.append(
                Problem(
                    "job_conflict",
                    number,
                    "Contract or dock cannot establish the job",
                    "Confirm the route and contract before assigning costs.",
                    sources,
                    severity="Hold",
                )
            )
            job = None
    rows = [r for p in posts for r in p.rows if r.source in refs]
    for code, selected in [
        ("missing_job", [r for r in rows if not r.job]),
        ("wrong_job", [r for r in rows if r.job and job and r.job != job]),
    ]:
        if selected:
            detail = (
                "Missing AP job"
                if code == "missing_job"
                else "AP job " + ", ".join(sorted({r.job for r in selected}))
            )
            action = (
                f"Check and recode to {job} from contract {doc.contract}."
                if job
                else "Obtain contract evidence before recoding."
            )
            problems.append(
                Problem(
                    code,
                    number,
                    detail,
                    action,
                    tuple(r.source for r in selected) + ((pdf_ref(doc),) if doc else ()),
                )
            )
    if doc:
        return Entry(
            **common,
            status="supported",
            amount=doc.total_cents,
            issued=doc.invoice_date,
            job=job,
            doc=doc,
        )
    if len(amounts) != 1 or None in amounts or len(dates) != 1:
        problems.append(
            Problem(
                "ap_conflict",
                number,
                "No reliable single AP amount or date",
                "Resolve conflicting postings and obtain the PDF.",
                refs,
                severity="Hold",
            )
        )
        return Entry(**common, status="conflict", amount=None, issued=None, job=None, doc=None)
    amount = next(iter(amounts))
    problems.append(
        Problem(
            "missing_pdf",
            number,
            f"Unknown · {money(amount)}",
            "Obtain this invoice’s own PDF. Hold payment and exclude from client billing.",
            refs,
            severity="Hold",
        )
    )
    return Entry(
        **common, status="missing", amount=amount, issued=next(iter(dates)), job=None, doc=None
    )


def link_files(data, docs, problems):
    files, requests, mappings = defaultdict(list), defaultdict(list), defaultdict(list)
    for doc in docs:
        files[key(doc.filename)].append(doc)
    for row in data.ap:
        if row.attachment:
            requests[row.attachment].append(row)
    for m in data.mappings:
        mappings[key(m.filename)].append(m)
    for filename, maps in sorted(mappings.items()):
        maps.sort(key=lambda x: x.source)
        matches = files[filename]
        owners = {(key(d.vendor), key(d.number)) for d in matches}
        if len(maps) > 1:
            problems.append(
                Problem(
                    "map_collision",
                    ", ".join(sorted({r.number for m in maps for r in requests[m.key]})),
                    f"{maps[0].filename} is referenced by multiple map rows",
                    "Verify ownership by printed reference.",
                    tuple(sorted(m.source for m in maps)),
                )
            )
        for m in sorted(maps, key=lambda x: x.source):
            identities = {(key(r.vendor_name), key(r.number)) for r in requests[m.key]}
            for identity in sorted(identities or {("", "")}):
                owner = next(iter(owners))[1] if len(owners) == 1 else None
                status = (
                    "orphan"
                    if not identities
                    else "absent"
                    if not matches
                    else "ambiguous"
                    if len(owners) != 1
                    or any(signature(d) != signature(matches[0]) for d in matches)
                    else "verified"
                    if identity in owners
                    else "wrong"
                )
                if status != "verified":
                    problems.append(
                        Problem(
                            status + "_attachment",
                            identity[1],
                            f'{m.filename} · printed owner {owner or "unverified"}',
                            "Check the link and locate the matching original.",
                            (m.source,)
                            + tuple(sorted(r.source for r in requests[m.key]))
                            + tuple(pdf_ref(d) for d in matches),
                        )
                    )
                yield Link(
                    m,
                    identity[1],
                    owner,
                    status,
                    matches[0].document_id if status == "verified" else None,
                )
    known = {m.key for m in data.mappings}
    for missing in sorted(requests.keys() - known):
        rows = sorted(requests[missing], key=lambda x: x.source)
        problems.append(
            Problem(
                "missing_mapping",
                rows[0].number,
                "Unknown attachment key",
                "Restore the mapping.",
                tuple(r.source for r in rows),
            )
        )


def reconcile(data: Inputs, invoices) -> Report:
    problems = []
    postings = tuple(group_postings(data.ap, problems))
    by_post, by_doc = defaultdict(list), defaultdict(dict)
    files = sorted(invoices, key=lambda d: (d.document_id, d.filename))
    for p in postings:
        for identity in {(key(r.vendor_name), key(r.number)) for r in p.rows}:
            by_post[identity].append(p)
    for doc in files:
        by_doc[key(doc.vendor), key(doc.number)].setdefault(doc.document_id, doc)
    entries = tuple(
        resolve(k, tuple(by_post[k]), tuple(by_doc[k].values()), problems)
        for k in sorted(by_post.keys() | by_doc.keys())
    )
    links = tuple(
        link_files(data, list({(d.document_id, d.filename): d for d in files}.values()), problems)
    )
    problems.extend(tracker_problems(data, entries, SABINE))
    trips, unmatched, credits = match_trips(entries, data.notices, ASCENSION, problems)
    gross = sum(p.amount or 0 for p in postings)
    duplicate = correction = 0
    for e in entries:
        if e.amount is None:
            continue
        amounts = [p.amount for p in e.postings if p.amount is not None]
        duplicate += sum(amounts[1:])
        correction += e.amount - (amounts[0] if amounts else 0)
    return Report(
        entries,
        postings,
        links,
        tuple(sorted(problems)),
        trips,
        unmatched,
        credits,
        gross,
        duplicate,
        correction,
    )
