"""Optional, local accounting comparison. No automatic payment decisions."""
from pathlib import Path
from zipfile import BadZipFile
import csv
import streamlit as st

from barge.ingest.workbooks import load_inputs
from barge.reconcile.identity import reconcile
from barge.reconcile.problems import money


def comparison(root: Path, invoices):
    try:
        inputs = load_inputs(root)
    except (OSError, ValueError, BadZipFile, csv.Error) as error:
        st.error("Accounting sources could not be verified. No comparison was published.")
        if isinstance(error, ValueError):
            st.text(str(error))
        return None, None
    return reconcile(inputs, invoices), inputs


def review(ledger, inputs):
    report = ledger.report
    st.subheader("Accounting review")
    st.caption(
        f"{len(inputs.ap)} AP allocations · {len(report.postings)} postings · "
        f"{len(report.entries)} invoice identities · {len(inputs.mappings)} mappings · "
        f"{len(inputs.notices)} notices"
    )
    if ledger.vendor.partial or report.unresolved:
        st.warning(
            f"Partial comparison. {report.unresolved} unresolved identities. "
            "Rejected files and conflicting amounts cannot be verified."
        )
    metrics = st.columns(3)
    metrics[0].metric("Verified PDF face value", money(ledger.trace("face").value))
    metrics[1].metric("Unknown · no matching PDF", money(ledger.trace("unknown").value))
    metrics[2].metric("Billed including unknown", money(ledger.trace("billed").value))
    st.caption(
        "USD · These are document amounts before contract checks. "
        "Missing invoices are excluded from supported cost."
    )
    with st.expander("Reconcile totals and inspect source records"):
        if not report.unresolved:
            st.text(
                f"AP postings {money(ledger.trace('ap').value)} − repeated postings {money(ledger.trace('duplicate_postings').value)} "
                f"+ PDF differences and additions {money(ledger.trace('posting_change').value)} = {money(ledger.trace('billed').value)}"
            )
        st.dataframe(
            [
                {
                    "Invoice": e.number,
                    "Evidence": e.status,
                    "Job": e.job or "Unverified",
                    "Amount": money(e.amount),
                    "Date": str(e.issued or "Unresolved"),
                    "PDF": ", ".join(d.filename for d in e.versions),
                    "AP sources": ", ".join(r.source for p in e.postings for r in p.rows),
                }
                for e in report.entries
            ],
            hide_index=True,
            width="stretch",
        )
        st.dataframe(
            [
                {
                    "Map row": l.mapping.source,
                    "File": l.mapping.filename,
                    "AP invoice": l.number,
                    "Printed owner": l.owner or "Unverified",
                    "Match": l.status,
                }
                for l in report.links
            ],
            hide_index=True,
            width="stretch",
        )
        st.dataframe(
            [
                {
                    "Barge": n.barge,
                    "Release": str(n.released),
                    "Sent": str(n.sent or "Missing"),
                    "Source": n.source,
                    "Idle trip": "Unmatched" if n in report.unmatched else "Linked",
                }
                for n in inputs.notices
            ],
            hide_index=True,
            width="stretch",
        )

    st.markdown("**Accounts team actions**")
    domains = sorted({p.domain for p in report.problems})
    filters = st.columns([2, 3])
    domain = filters[0].radio(
        "Source", ["All", *domains], horizontal=True, label_visibility="collapsed"
    )
    term = (
        filters[1]
        .text_input(
            "Search actions",
            placeholder="Find an invoice, barge or issue",
            label_visibility="collapsed",
        )
        .strip()
        .casefold()
    )
    issues = sorted(report.problems, key=lambda p: ("Hold", "Review", "Info").index(p.severity))
    rows = [
        {
            "Priority": p.severity,
            "Source": p.domain,
            "Reference": p.number,
            "Finding": p.detail,
            "Next action": p.action,
            "Evidence": " · ".join(p.sources),
        }
        for p in issues
        if (domain == "All" or domain == p.domain)
        and term in " ".join((p.number, p.detail, p.action, *p.sources)).casefold()
    ]
    if rows:
        st.dataframe(
            rows,
            hide_index=True,
            width="stretch",
            height=min(380, 52 + len(rows) * 68),
            row_height=68,
            column_config={
                "Finding": st.column_config.TextColumn(width="medium"),
                "Next action": st.column_config.TextColumn(width="medium"),
                "Evidence": st.column_config.TextColumn(width="medium"),
            },
        )
        with st.expander("Read full actions and evidence"):
            for row in rows:
                st.text(
                    f"{row['Reference']} · {row['Finding']}\n{row['Next action']}\n{row['Evidence']}"
                )
    else:
        st.caption("No matching items.")
    st.divider()
