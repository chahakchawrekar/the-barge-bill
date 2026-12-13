"""The financial review and revision-scoped drill paths."""
from collections import defaultdict
from datetime import date
import streamlit as st

from barge.reconcile.identity import SABINE, ASCENSION, TENSAS
from barge.reconcile.problems import money
from barge.ledger.trace import total
from barge.ui.viewer import document_detail
from barge.ui.pricing import select_source
from barge.rules.eia import URL, Index

NAMES = {SABINE: "Sabine", ASCENSION: "Ascension", TENSAS: "Tensas"}
LABELS = {
    "billed": "Total billed",
    "face": "PDF subtotal",
    "unknown": "Missing PDFs",
    "open": "Open disputes",
    "held": "Payment hold",
    "payable": "Calculated payable",
    "clear": "Clear for payment",
    "dispute_count": "Disputed invoices",
    "invoice_count": "Invoices",
    "pdf_count": "Verified PDFs",
    "unknown_count": "Missing invoices",
    "line_count": "Charge lines",
    "correction": "Credits applied",
    "client_total": "Client adjustments",
    "client_ready": "Ready to bill",
    "client_idle": "Idle",
    "client_fuel": "Fuel",
    "client_freight": "Potential freight",
    "client_tons": "Billed tons",
    "client_used": "Eligible tons",
    "client_blocked_idle": "Excluded idle",
    "client_held": "Billing hold",
    "ap": "AP postings",
    "duplicate_postings": "Duplicate postings",
    "posting_change": "Posting differences",
    "gross": "Gross excess",
    "pending": "Pending credits",
    "unverified": "Unpriced charges",
    "economic": "Service cost",
    "resolved_count": "Resolved charges",
    "open_count": "Disputed rows",
    "principal": "Cost reductions",
    "bridge": "Timing difference",
    "allocation_count": "AP allocations",
    "posting_count": "AP transactions",
}
S = st.session_state


def period(p):
    return date.fromisoformat(p + "-01").strftime("%b %Y") if p else "All months"


def fmt(value, unit="cents"):
    if value is None:
        return "Unverified"
    if unit == "tons":
        return f"{value:,.2f} t"
    if unit == "count":
        return f"{value:,}"
    return ("−" if value < 0 else "") + money(abs(value))


def push(kind, *args):
    S.trail = (*S.get("trail", ()), (kind, *args))


def back():
    S.trail = S.trail[:-1]
    if S.trail and S.trail[-1][0] == "source":
        _, digest, page, row = S.trail[-1]
        S.document = digest
        S["page" + digest] = page
        S.choices[f"{digest}:{page}"] = row


def clear():
    S.trail = ()


def source(ref):
    select_source(ref)
    push("source", ref.source.digest, ref.source.page, ref.source.row)


def raw(digest, page, row):
    S.document = digest
    S["page" + digest] = page
    S.setdefault("choices", {})[f"{digest}:{page}"] = row
    push("source", digest, page, row)


def action(label, key, callback, *args, **opts):
    return st.button(label, key=key, on_click=callback, args=args, width="stretch", **opts)


def metric(ledger, name, p="", job="", *, key="", title=None, style=""):
    n = ledger.trace(name, p, job)
    label = fmt(n.value, n.unit)
    if title:
        label = f"{title}  \n**{label}**" if style else f"{title}  ·  {label}"
    action(
        label,
        style + key + name + p + job,
        push,
        "metric",
        n.key,
        ledger.revision,
        help="Inspect " + LABELS.get(name, name).lower(),
    )


def _sort():
    S.sort_order = S.trace_order


def _values(rows, unit):
    return fmt(total((r.value for r in rows), unit), unit)


def _trace(session, key, revision, invoice=None):
    l = session.ledger
    n = l.resolve(key, revision)
    st.subheader(
        "  ·  ".join(
            filter(
                None,
                (LABELS.get(key.name, key.name), NAMES.get(key.job), period(key.month), invoice),
            )
        )
    )
    rows = l.leaves(n)
    if invoice:
        rows = [x for x in rows if x.key.invoice == invoice]
    st.caption(f"{_values(rows,n.unit)} {('USD' if n.unit=='cents' else '')} · {n.reason}")
    if n.residual:
        st.caption(f"Monthly rounding difference {fmt(n.residual)} USD, included once.")
    if key.name.startswith("client_") and not invoice:
        fields = ["idle", "fuel", "held", "ready", "blocked_idle"]
        if key.job in ("", SABINE):
            fields += ["freight"]
        if key.job in ("", ASCENSION):
            fields += ["tons", "used"]
        fields = [f for f in fields if "client_" + f != key.name]
        with st.container(horizontal=True):
            for f in fields:
                child = l.trace("client_" + f, key.month, key.job)
                st.button(
                    f"{LABELS[child.key.name]} · {fmt(child.value,child.unit)}",
                    key="break" + f,
                    on_click=push,
                    args=("metric", child.key, revision),
                )
        if key.job == ASCENSION and key.month:
            m = l.clients.month(key.job, key.month)
            if isinstance(m.index, Index):
                st.caption(
                    f"[EIA monthly diesel]({URL}) · {m.index.value} USD/gal · release {m.index.release} · retrieved {m.index.retrieved:%Y-%m-%d %H:%M UTC}"
                )
        if key.job in ("", ASCENSION):
            with st.expander("Cumulative tonnage · earlier months included"):
                for a in l.clients.cap:
                    if key.month and a.freight.month > key.month:
                        continue
                    f = a.freight
                    label = f"{f.issued} · {f.number} · Row {f.ordinal} · {fmt(a.before,'tons')} available − {fmt(a.used,'tons')} used = {fmt(a.after,'tons')}"
                    if f.line_id in l.decisions:
                        action(label, "ton" + f.line_id, source, l.decisions[f.line_id])
                    else:
                        st.text(label)
    if not rows:
        st.info("No contributing records for this selection.")
        return
    if invoice:
        if all(r.source is None for r in rows):
            st.warning("No matching PDF. This invoice is excluded from payment and recovery.")
            for ref in dict.fromkeys(ref for r in rows for ref in r.refs):
                st.text(ref)
            return
        for r in rows:
            d = l.decisions.get(r.key.line)
            if r.source is None:
                st.text(" · ".join(r.refs))
                continue
            title = (
                f"Row {d.line.ordinal} · {d.line.barge or 'Credit memo'}" if d else "Open invoice"
            )
            left, right = st.columns([1, 2])
            with left:
                action(title, "line" + repr(r.key), source, r)
            with right:
                action(
                    f"{fmt(r.value,r.unit)} · {d.line.kind.title() if d else 'PDF'} · {r.reason}",
                    "explain" + repr(r.key),
                    source,
                    r,
                    type="tertiary",
                )
                if r.exact is not None and r.value != r.exact:
                    st.caption(
                        f"Unrounded share {r.exact/100:f} USD · allocated after monthly rounding"
                    )
                if r.refs:
                    st.caption(" · ".join(r.refs))
        return
    groups = defaultdict(list)
    for r in rows:
        groups[r.key.invoice].append(r)
    options = ["Invoice A–Z", "Invoice Z–A", "Largest amount"]
    order = st.selectbox(
        "Sort contributions",
        options,
        index=options.index(S.get("sort_order", options[0])),
        key="trace_order",
        on_change=_sort,
    )
    keys = sorted(groups, reverse=order == "Invoice Z–A")
    if order == "Largest amount":
        keys.sort(key=lambda k: sum(x.value or 0 for x in groups[k]), reverse=True)
    with st.container(height=385, border=False):
        for i, number in enumerate(keys):
            group = groups[number]
            left, mid, right = st.columns([2, 2, 3], vertical_alignment="center")
            with left:
                action(number, "invoice" + str(i) + number, push, "metric", key, revision, number)
            with mid:
                action(
                    _values(group, n.unit),
                    "subtotal" + str(i),
                    push,
                    "metric",
                    key,
                    revision,
                    number,
                )
            right.caption(
                " · ".join(sorted({period(x.key.month) for x in group}))
                + (
                    " · AP only"
                    if not group[0].source
                    else " · "
                    + ", ".join(
                        dict.fromkeys(
                            l.decisions[x.key.line].line.kind.title()
                            for x in group
                            if x.key.line in l.decisions
                        )
                    )
                )
            )


@st.dialog("Review evidence", width="large", on_dismiss=clear)
def evidence(session):
    if not S.trail:
        return
    with st.container(horizontal=True):
        if len(S.trail) > 1:
            st.button("Back", icon=":material/arrow_back:", on_click=back)
        if st.button("Return to dashboard", icon=":material/dashboard:"):
            clear()
            st.rerun()
    kind, *args = S.trail[-1]
    if kind == "source":
        document_detail(session)
    elif kind == "metric":
        _trace(session, *args)
    elif kind == "issue":
        issue = args[0]
        st.subheader(issue.number)
        st.text(issue.detail)
        st.info(issue.action)
        for ref in issue.sources:
            st.text(ref)
        for line in issue.line_ids:
            d = session.ledger.decisions.get(line)
            if d:
                action(f"{d.number} · Row {d.line.ordinal}", "issue" + line, source, d)
        for e in session.ledger.report.entries:
            if e.number not in issue.number.split(", "):
                continue
            for doc in e.versions:
                if doc.document_id in session.documents:
                    action("Inspect " + doc.filename, "ver" + doc.document_id, source, doc.lines[0])


def client_table(l, p):
    st.subheader("Client billing")
    months = [p] if p else sorted({m.month for m in l.clients.months})
    for start in range(0, len(months), 3):
        visible = months[start : start + 3]

        def cols():
            return st.columns(
                [1.24] + [1] * len(visible) + ([1.1] if not p else []), vertical_alignment="center"
            )

        for col, name in zip(
            cols(), ["Client", *(period(x) for x in visible)] + (["All months"] if not p else [])
        ):
            col.caption(name)
        for job in (*NAMES, ""):
            cells = cols()
            cells[0].markdown(f"**{NAMES.get(job,'Total')}**")
            for col, month in zip(cells[1:], visible + ([] if p else [""])):
                with col:
                    hold = l.trace("client_held", month, job).value
                    if hold and job and month:
                        n = l.trace("client_total", month, job)
                        action(
                            fmt(n.value) + " *",
                            "heldcell" + month + job,
                            push,
                            "metric",
                            n.key,
                            l.revision,
                            help="Includes provisional storage. Inspect the hold.",
                        )
                    else:
                        metric(l, "client_total", month, job, key="cell" + str(start))
        if p or start + 3 >= len(months):
            break
    if l.trace("client_held", p).value:
        st.caption("∗ Includes provisional storage. Ready to bill excludes the hold.")
    left, right = st.columns(2)
    with left:
        metric(l, "client_ready", p, title="Ready to bill", key="ready")
    with right:
        metric(l, "client_freight", p, SABINE, title="Separate freight", key="potential")


def disputes(l, p):
    st.subheader("Open disputes")
    node = l.trace("open", p)
    rows = defaultdict(list)
    for x in l.leaves(node):
        rows[x.key.invoice].append(x)
    if not rows:
        st.caption("No open disputes in this period.")
    for invoice, group in rows.items():
        a, b = st.columns([1.2, 1])
        with a:
            action(invoice, "disp" + invoice, push, "metric", node.key, l.revision, invoice)
        with b:
            action(
                _values(group, "cents"),
                "amt" + invoice,
                push,
                "metric",
                node.key,
                l.revision,
                invoice,
            )
    metric(l, "dispute_count", p, title="Disputed invoices", key="count")


def attention(session, p):
    l = session.ledger
    st.subheader("Review queue")
    filters, search = st.columns([2, 3])
    category = filters.selectbox(
        "Category",
        key="action_category",
        options=[
            "All actions",
            "Vendor disputes",
            "Missing evidence",
            "Accounting",
            "Review holds",
            "Client exclusions",
            "Resolved credits",
        ],
        label_visibility="collapsed",
    )
    term = (
        search.text_input(
            "Search review queue",
            key="search_actions",
            placeholder="Find an invoice, barge or issue",
            label_visibility="collapsed",
        )
        .strip()
        .casefold()
    )
    items = []

    def add(group, number, text, handler, *args):
        if category not in ("All actions", group) or term not in f"{number} {text}".casefold():
            return
        items.append((group, number, text, handler, args))

    for d in l.vendor.rows:
        if p and d.month != p:
            continue
        head = f"{d.line.barge or 'Memo'} · {d.line.kind} · "
        if d.open:
            add(
                "Vendor disputes",
                d.number,
                head + fmt(d.open) + " open · Request a correction",
                source,
                d,
            )
        if d.held:
            add(
                "Review holds",
                d.number,
                head + "Obtain the terminal record before release",
                source,
                d,
            )
        if d.status == "Resolved":
            add(
                "Resolved credits",
                d.number,
                head + "Credit applied once · Verify posting",
                source,
                d,
            )
        if d.status in ("Unknown", "Pending", "Review"):
            add("Review holds", d.number, head + d.reason, source, d)
    for e in l.vendor.missing:
        if not p or e.issued.isoformat()[:7] == p:
            add(
                "Missing evidence",
                e.number,
                "Request the original PDF · " + fmt(e.amount),
                push,
                "metric",
                l.trace("unknown", p).key,
                l.revision,
                e.number,
            )
    for c in l.clients.lines:
        if (
            (not p or p == c.month)
            and c.cost
            and c.amount == 0
            and c.category in ("idle", "excluded")
        ):
            d = l.decisions[c.line_id]
            add("Client exclusions", d.number, f"{d.line.barge} · {c.kind} · {c.reason}", source, d)
    for issue in l.problems:
        if session.mode == "demo" and issue.code in ("unposted", "unmatched_notice"):
            continue
        if issue.code in (
            "placement_conflict",
            "missing_pdf",
            "settled_repeat",
            "credit_reference",
            "repeated_service",
        ):
            continue
        if p and not any(k.month == p for k in l.by_problem[issue.id]):
            continue
        add(
            "Review holds" if issue.severity == "Hold" else "Accounting",
            issue.number,
            issue.detail + " · " + issue.action,
            push,
            "issue",
            issue,
        )
    if not items:
        st.caption("No matching actions.")
    else:
        with st.container(height=280, border=False):
            for i, (group, num, reason, handler, args) in enumerate(items):
                a, b, c = st.columns([1.5, 1.5, 6], vertical_alignment="center")
                a.caption(group)
                with b:
                    action(num, "attention" + str(i), handler, *args)
                with c:
                    action(reason, "reason" + str(i), handler, *args, type="tertiary")


def overview(session, p):
    l = session.ledger
    if session.blocked:
        st.warning(
            "Partial review. Resolve unverified inputs before relying on totals. Failed files contribute no charges."
        )
    if l.coverage.empty:
        st.info("No invoices yet. Upload one or more PDFs to start a review.")
        return
    for col, (name, sub, txt) in zip(
        st.columns(4),
        [
            ("billed", "face", "PDF subtotal"),
            ("open", "open_count", "Disputed rows"),
            ("unknown", "unknown_count", "Missing invoices"),
            ("clear", "held", "Payment hold"),
        ],
    ):
        with col:
            with st.container(key="tile_" + name):
                action(
                    LABELS[name]
                    if not (session.blocked and name == "clear")
                    else "Provisional after holds",
                    "head" + name,
                    push,
                    "metric",
                    l.trace(name, p).key,
                    l.revision,
                )
                metric(l, name, p, style="value_")
                metric(l, sub, p, title=txt, key="sub_")
    with st.container(horizontal=True, key="quick"):
        for name in ("invoice_count", "pdf_count", "line_count", "payable", "correction"):
            n = l.trace(name, p)
            st.button(
                f"{LABELS[name]} · {fmt(n.value,n.unit)}",
                key="quick" + name,
                on_click=push,
                args=("metric", n.key, l.revision),
            )
    left, right = st.columns([2.1, 1])
    with left:
        with st.container(border=True, key="clients"):
            client_table(l, p)
    with right:
        with st.container(border=True, key="disputes"):
            disputes(l, p)
    with st.container(border=True, key="attention"):
        attention(session, p)
    with st.expander("Reconciliation and data sources"):
        for i, name in enumerate(
            (
                "ap",
                "duplicate_postings",
                "posting_change",
                "allocation_count",
                "posting_count",
                "gross",
                "principal",
                "pending",
                "unverified",
                "bridge",
                "economic",
                "resolved_count",
            )
        ):
            metric(l, name, p, title=LABELS[name], key="bridge")
        st.caption(
            "AP postings − repetitions + posting changes reconcile to billed across the full review. Signed memo amounts remain in the posting month."
        )
        st.caption(f"Ledger revision {l.revision}")
        for snap in session.book.snapshots:
            st.markdown(
                f"[EIA Gulf Coast No. 2 diesel]({URL}) · release {snap.release} · retrieved {snap.retrieved:%Y-%m-%d %H:%M UTC}"
            )
            st.caption(snap.id)
        st.caption(" · ".join(l.versions))
