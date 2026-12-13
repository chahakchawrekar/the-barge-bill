"""Link service evidence without allocating credits or deciding notice eligibility."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from itertools import combinations

from barge.ingest.workbooks import Notice
from barge.policy import POLICY, normalized
from barge.reconcile.problems import Problem, key, pdf_ref


@dataclass(frozen=True)
class Trip:
    line_id: str
    number: str
    job: str
    barge: str
    kind: str
    release: date | None
    notices: tuple[Notice, ...]
    placement_line: str | None = None
    review: bool = False
    csv_release: bool = False


def period(line):
    if line.kind == "demurrage":
        return (
            line.origin_placed,
            line.origin_released,
            line.destination_placed,
            line.destination_released,
        )
    if line.kind == "storage":
        return line.fleet_in, line.fleet_out
    return line.load, line.unload


def signature(line):
    origin = normalized(getattr(line, "origin", ""))
    dock = normalized(line.destination)
    for route in POLICY.routes:
        if dock in route.docks and (line.kind == "storage" or origin in route.origins):
            return (route.origin if origin else "", route.dock, *period(line))
    return (origin, dock, *period(line))


def match_trips(entries, notices, ascension, problems):
    groups = defaultdict(list)
    credits, trips, links = [], [], []
    records = {}
    for entry in entries:
        if not entry.doc or not entry.job:
            continue
        for line in entry.doc.lines:
            if line.kind == "credit":
                credits.append((entry, line))
            elif line.kind != "fuel":
                groups[entry.job, key(line.barge), line.kind].append((entry, line))
                records[line.id] = (entry, line)
    notice_index = defaultdict(list)
    for n in sorted(notices, key=lambda n: n.source):
        notice_index[key(n.barge), n.released].append(n)
    used = set()
    for (job, barge, kind), pairs in sorted(groups.items()):
        for (a, x), (b, y) in combinations(pairs, 2):
            exact = signature(x) == signature(y)
            t, u = period(x), period(y)
            overlap = any(
                max(t[i], u[i]) < min(t[i + 1], u[i + 1])
                for i in range(0, len(t), 2)
                if t[i + 1] and u[i + 1]
            )
            if not (exact or overlap):
                continue
            strong = exact and None not in t
            problems.append(
                Problem(
                    "repeated_service" if strong else "service_overlap",
                    f"{a.number}, {b.number}",
                    f"{x.barge} · {kind} · "
                    + ("identical trip" if strong else "overlapping times"),
                    "Check both service rows and any referenced memo before settlement.",
                    (pdf_ref(a.doc, x), pdf_ref(b.doc, y)),
                    "Trip evidence",
                    "Review",
                    (x.id, y.id),
                )
            )
        for e, line in pairs:
            release = None
            placement = None
            review = False
            csv_release = False
            if kind == "demurrage":
                release = line.destination_released.date()
            if kind == "storage":
                options = [
                    (d, r)
                    for d, r in groups.get((job, barge, "demurrage"), ())
                    if line.fleet_in <= r.destination_placed <= line.fleet_out
                    and line.fleet_out <= r.destination_released
                ]
                # Two bills for exactly the same event still identify a single release.
                if len({signature(r) for _, r in options}) == 1:
                    other, match = options[0]
                    placement = match.id
                    release = match.destination_released.date()
                    if match.destination_placed != line.fleet_out:
                        review = True
                        problems.append(
                            Problem(
                                "placement_conflict",
                                e.number,
                                f"{line.barge} · fleet out {line.fleet_out:%F %R}, placement {match.destination_placed:%F %R}",
                                "Obtain the terminal record before releasing this charge.",
                                (pdf_ref(e.doc, line), pdf_ref(other.doc, match)),
                                "Trip evidence",
                                "Hold",
                                (line.id, match.id),
                            )
                        )
                elif job == ascension and not options and not groups.get((job, barge, "demurrage")):
                    # A single unduplicated fleet event and a unique release in its
                    # service window can stand alone. Never choose the nearest date.
                    dates = {
                        day
                        for name, day in notice_index
                        if name == barge and line.fleet_out.date() <= day <= e.issued
                    }
                    if len(dates) == 1 and len({signature(r) for _, r in pairs}) == 1:
                        release = next(iter(dates))
                        csv_release = True
                if release is None and (job == ascension or options):
                    review = True
                    problems.append(
                        Problem(
                            "release_unresolved",
                            e.number,
                            f"{line.barge} · no unique release",
                            "Confirm the matching trip before applying notice evidence.",
                            (pdf_ref(e.doc, line),),
                            "Trip evidence",
                            "Review",
                            (line.id,),
                        )
                    )
            matched = (
                tuple(notice_index.get((barge, release), ()))
                if job == ascension and release
                else ()
            )
            used.update(matched)
            if job == ascension and release and not matched and line.billed_cents:
                problems.append(
                    Problem(
                        "missing_notice",
                        e.number,
                        f"{line.barge} · release {release}",
                        "Request written notice for this release.",
                        (pdf_ref(e.doc, line),),
                        "Notice",
                        "Review",
                        (line.id,),
                    )
                )
            trips.append(
                Trip(
                    line.id,
                    e.number,
                    job,
                    line.barge,
                    kind,
                    release,
                    matched,
                    placement,
                    review,
                    csv_release,
                )
            )
    for entry, memo in credits:
        candidates = [
            t
            for t in trips
            if t.job == entry.job
            and key(records[t.line_id][0].vendor) == key(entry.vendor)
            and t.number == key(memo.reference)
            and (not memo.barge or key(t.barge) == key(memo.barge))
            and (not memo.released or t.release == memo.released)
        ]
        if len(candidates) == 1:
            target = candidates[0]
            links.append((memo.id, target.line_id))
            doc, row = records[target.line_id]
            problems.append(
                Problem(
                    "credit_reference",
                    entry.number,
                    f"Memo names {doc.number}, {row.barge}",
                    "Verify the credit posting once at settlement.",
                    (pdf_ref(entry.doc, memo), pdf_ref(doc.doc, row)),
                    "Trip evidence",
                    "Info",
                    (memo.id, row.id),
                )
            )
        else:
            problems.append(
                Problem(
                    "credit_pending",
                    entry.number,
                    "Credit has no unique target row",
                    "Confirm the target invoice and trip.",
                    (pdf_ref(entry.doc, memo),),
                    "Trip evidence",
                    "Hold",
                    (memo.id,),
                )
            )
    unmatched = tuple(sorted((n for n in notices if n not in used), key=lambda n: n.source))
    for n in unmatched:
        problems.append(
            Problem(
                "unmatched_notice",
                n.barge,
                f"No matching idle release on {n.released}",
                "Retain for future invoices.",
                (n.source,),
                "Notice",
                "Info",
            )
        )
    return tuple(trips), unmatched, tuple(links)
