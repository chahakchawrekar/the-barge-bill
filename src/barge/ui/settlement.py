"""Review a single vendor run. No payment or client billing actions."""
import streamlit as st
from barge.reconcile.problems import money
from barge.ui.pricing import select_source


def settlement(ledger):
    if not ledger or ledger.coverage.empty:
        return None
    run = ledger.vendor
    total = run.total
    st.subheader("Vendor settlement")
    if run.partial:
        st.warning(
            f"Partial calculation. Verify unresolved evidence before payment. Unpriced charges {money(total.unverified)} USD · Unapplied credits {money(total.pending)} USD."
        )
    cols = st.columns(4)
    for col, label, value in zip(
        cols,
        (
            "Calculated payable",
            "Open disputes",
            "Payment hold",
            "Provisional subtotal" if run.partial else "Clear for payment",
        ),
        (ledger.trace(name).value for name in ("payable", "open", "held", "clear")),
    ):
        col.metric(label, money(value))
    st.caption(
        f"{len(run.disputes)} open rows on {len(set(r.number for r in run.disputes))} invoices · {len(run.resolved)} resolved · {len(run.missing)} missing PDFs ({money(total.unknown)} USD excluded) · Review only"
    )
    st.text(
        f"PDFs net of credits {money(total.face)} − open disputes {money(total.open)}"
        + (
            f" − unpriced {money(total.unverified)} + pending credits {money(total.pending)}"
            if total.pending or total.unverified
            else ""
        )
        + f" = {money(total.payable)} USD"
    )
    for r in run.rows:
        if not r.memo:
            continue
        left, right = st.columns([1, 3])
        left.button(
            f"Memo {r.number}",
            key="memo" + r.line.id,
            on_click=select_source,
            args=(r,),
            width="stretch",
        )
        right.markdown(
            f"**{money(r.face)} USD** · {r.reason}  \nCorrected excess {money(r.correction)} · Cost reduction {money(r.principal)} · Pending {money(r.pending)}"
        )
    if run.problems:
        with st.expander("Billing checks and credit history"):
            for issue in run.problems:
                st.text(f"{issue.number} · {issue.detail}")
                st.caption(issue.action + " " + " · ".join(issue.sources))
    with st.expander("Monthly reconciliation and all settlement decisions"):
        st.caption(
            f"Revision {ledger.revision} · USD. Posting month follows the signed invoice or memo. The timing difference equals payable minus cost assigned to the original charge month."
        )
        st.dataframe(
            [
                {
                    "Month": m.period,
                    "PDF net": money(m.face),
                    "AP only": money(m.unknown),
                    "Billed": money(m.billed),
                    "Gross excess": money(m.gross),
                    "Corrected": money(m.correction),
                    "Open": money(m.open),
                    "Unpriced": money(m.unverified),
                    "Pending credit": money(m.pending),
                    "Payable": money(m.payable),
                    "Held": money(m.held),
                    "After holds": money(m.clear),
                    "Service cost": money(m.economic),
                    "Timing difference": money(m.bridge),
                }
                for m in (*run.months, total)
            ],
            hide_index=True,
            width="stretch",
        )
        st.caption(
            "Credit allocations appear on both the memo and its target for tracing. Totals count them once on the target."
        )
        st.dataframe(
            [
                {
                    "Month": r.month,
                    "Invoice": r.number,
                    "Row": r.line.ordinal,
                    "Barge": r.line.barge,
                    "Kind": r.line.kind,
                    "Decision": r.status,
                    "Billed": money(r.face),
                    "Expected": money(r.expected),
                    "Gross excess": money(r.gross),
                    "Corrected": money(r.correction),
                    "Cost reduction": money(r.principal),
                    "Open": money(r.open),
                    "Held": money(r.held),
                    "Service cost": money(r.economic),
                    "Reason": r.reason,
                }
                for r in run.rows
            ],
            hide_index=True,
            width="stretch",
        )
    return run


def detail(records, line_id):
    r = records.get(line_id)
    if not r:
        return
    st.markdown(f"**{r.status} · Expected {money(r.expected)} · Open {money(r.open)} USD**")
    st.caption(r.reason)
    if r.memo or r.correction or r.principal or r.duplicate_of:
        st.text(
            f"Gross excess {money(r.gross)} · Corrected {money(r.correction)} · Cost reduction {money(r.principal)} · Pending {money(r.pending)} USD"
        )
    if r.target:
        st.button("View credited charge", on_click=select_source, args=(records[r.target],))
    if r.duplicate_of:
        st.button("View original service", on_click=select_source, args=(records[r.duplicate_of],))
    for memo in records.values():
        if memo.target == line_id:
            st.button(
                f"View credit {memo.number}",
                key="linked" + memo.line.id,
                on_click=select_source,
                args=(memo,),
            )
    if r.duplicate_of or r.correction or r.principal:
        st.caption(
            "The underlying contract calculation below precedes duplicate and credit adjustments."
        )
