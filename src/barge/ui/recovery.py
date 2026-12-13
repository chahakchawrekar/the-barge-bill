"""Calculation evidence in the invoice viewer, prior to dashboard and export."""
import streamlit as st
from barge.reconcile.identity import ASCENSION, SABINE, TENSAS
from barge.reconcile.problems import money
from barge.rules.eia import Missing, Index
from barge.ui.pricing import select_source

NAMES = {SABINE: "Sabine", ASCENSION: "Ascension", TENSAS: "Tensas"}


def tons(value):
    return f"{value:,.2f}" if value is not None else "unknown"


def proof(ledger, book):
    run = ledger.vendor if ledger else None
    if not run or not run.rows:
        return None
    result = ledger.clients
    by_id = {r.line.id: r for r in run.rows}
    with st.expander("Client contract calculations"):
        st.caption(f"{len(result.months)} client months · USD · {result.source} · {result.version}")
        if result.partial:
            st.warning("Partial evidence. Review unknown quantities and costs before billing.")
        if result.missing:
            st.caption(f"{len(result.missing)} invoices lack PDFs and contribute no client cost.")
        for m in result.months:
            label = f"{NAMES[m.job]} · {m.month}"
            left, right = st.columns([1, 3])
            left.markdown(f"**{label}**")
            suffix = f" · {money(m.held)} held · {money(m.ready)} ready" if m.held else ""
            right.text(
                f"Idle {money(m.idle)} · Fuel {money(m.fuel).replace('-', '−')} · Total {money(m.total)}{suffix}"
            )
            if m.job == SABINE:
                right.caption(
                    f"Separate potential freight {money(m.freight)} · Fuel rounding residual {money(m.fuel_residual)}"
                )
            if m.job == ASCENSION:
                detail = f"{tons(m.tons)} billed tons · {tons(m.used)} eligible tons"
                if isinstance(m.index, Index):
                    detail += f" · EIA {m.index.value} USD/gal · released {m.index.release}"
                elif isinstance(m.index, Missing):
                    detail += " · " + m.index.reason
                right.caption(detail)
        st.caption(
            "Sabine includes markup once per monthly category. Ascension uses notice-qualified idle and a separate monthly diesel adjustment. Tensas costs are covered by its lump sum."
        )
        for a in result.cap:
            f = a.freight
            if a.used and a.used < f.tons:
                left, right = st.columns([1, 3])
                left.button(
                    f"Inspect {f.number} · {f.ordinal}",
                    on_click=select_source,
                    args=(by_id[f.line_id],),
                    key="cap-" + f.line_id,
                )
                right.text(
                    f"Cap reached · {tons(a.used)} of {tons(f.tons)} tons qualify on this row."
                )
        if any(isinstance(m.index, Missing) for m in result.months):
            st.button("Retry client diesel prices", on_click=book.retry)
    return result


def detail(result, line_id):
    if not result:
        return
    r = next((r for r in result.lines if r.line_id == line_id), None)
    if not r:
        return
    st.caption(f"Client rule {r.rule} · {r.reason}")
    if r.notice and r.notice.notice:
        n = r.notice.notice
        st.text(f"{n.source} · Released {n.released} · Sent {n.sent} · {n.channel}")
    if r.category == "tons":
        a = next(a for a in result.cap if a.freight.line_id == line_id)
        st.text(
            f"Cap · {tons(a.before)} available · {tons(a.used)} used · {tons(a.after)} remaining"
        )
        m = result.month(r.job, r.month)
        st.caption(m.reasons[0])
        if isinstance(m.index, Index):
            st.caption(f"Invoice-month EIA snapshot {m.index.snapshot_id}")
