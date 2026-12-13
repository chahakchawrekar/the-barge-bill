"""Review the two vendor transportation rules at invoice-line scope."""
from pathlib import Path
import os
import streamlit as st

from barge.policy import POLICY
from barge.reconcile.problems import money
from barge.rules.eia import IndexBook, Index, URL, load_pin
from barge.rules.vendor import PriceCheck


def select_source(check):
    ref = check.source
    state = st.session_state
    if state.get("trail") and state.trail[-1][0] == "source":
        previous = state.document
        page = state.get("page" + previous, 1)
        row = state.choices.get(f"{previous}:{page}", 1)
        state.trail = (
            *state.trail[:-1],
            ("source", previous, page, row),
            ("source", ref.digest, ref.page, ref.row),
        )
    state.document = ref.digest
    state["page" + ref.digest] = ref.page
    scope = f"{ref.digest}:{ref.page}"
    state.setdefault("choices", {})[scope] = ref.row
    state["query" + scope] = ""


def index_book():
    folder = Path(os.getenv("BARGE_EIA_DIR", "private/snapshots"))
    state = st.session_state
    if "index_book" not in state:
        try:
            baseline = load_pin(folder)
        except (ValueError, OSError, KeyError, TypeError):
            baseline = None
        state.index_book = IndexBook(baseline)
        state.pin_missing = baseline is None
    return state.index_book


def pricing(ledger, book):
    checks = [r.check for r in ledger.vendor.rows if isinstance(r.check, PriceCheck)]
    if not checks:
        return {}
    state = st.session_state
    exceptions = [c for c in checks if c.status != "Accept"]
    unknown = [c for c in exceptions if c.status == "Unknown"]
    st.subheader("Freight and fuel")
    if state.pin_missing:
        st.warning(
            "No verified local diesel snapshot. Only verified live observations can be used."
        )
    if ledger.vendor.partial or unknown:
        st.warning("Partial results. Unverified charges are excluded from the excess total.")
    cols = st.columns(3)
    for col, kind, label in zip(cols[:2], ("freight", "fuel"), ("Base freight", "Fuel escalators")):
        rows = [c for c in checks if c.kind == kind]
        col.metric(label, f'{sum(c.status=="Accept" for c in rows)} of {len(rows)} matched')
    cols[2].metric("Excess billed · USD", money(ledger.trace("price_excess").value))
    st.caption(
        f"{len(checks)-len(unknown)} rows checked · {len(unknown)} unverified · "
        f"{len(exceptions)} to inspect · Before credit settlement. Other charge types are excluded."
    )
    if exceptions:
        widths = [2.5, 1.3, 1.2, 1.2, 1.2, 1.6]
        for col, name in zip(
            st.columns(widths),
            ("Source invoice · row", "Barge", "Billed", "Expected", "Excess", "Reason"),
        ):
            col.markdown(f"**{name}**")
        for c in exceptions:
            cells = st.columns(widths)
            cells[0].button(
                f"Open {c.number} · {c.ordinal}",
                key="price" + c.line_id,
                on_click=select_source,
                args=(c,),
                width="stretch",
            )
            for col, text in zip(
                cells[1:],
                (
                    c.barge,
                    money(c.requested_cents),
                    money(c.expected_cents),
                    money(c.excess_cents),
                    ", ".join(c.flags).replace("_", " "),
                ),
            ):
                col.text(text)
    with st.expander("Calculation records and EIA evidence"):
        st.caption(f"{POLICY.source} · {POLICY.version} · {POLICY.digest}")
        st.markdown(f"[EIA Gulf Coast No 2 Diesel Retail Prices · monthly USD per gallon]({URL})")
        for snap in book.snapshots:
            st.text(
                f"Release {snap.release} · retrieved {snap.retrieved.isoformat()} · snapshot {snap.id}"
            )
        if (bundle := book.session_bundle()) is not None:
            st.download_button(
                "Download session EIA observations",
                data=bundle,
                file_name="eia-observations.json",
                mime="application/json",
            )
        st.dataframe(
            [
                {
                    "Invoice": c.number,
                    "Row": c.ordinal,
                    "Charge": c.kind,
                    "Barge": c.barge,
                    "Decision": c.status,
                    "Printed tons": str(c.printed_tons),
                    "Contract tons": str(c.tons),
                    "Printed rate": str(c.printed_rate),
                    "Contract rate": str(c.rate),
                    "Billed": money(c.requested_cents),
                    "Expected": money(c.expected_cents),
                    "Payable before credits": money(c.payable_cents),
                    "Evidence": c.calculation,
                }
                for c in checks
            ],
            hide_index=True,
            width="stretch",
        )
    if any(c.kind == "fuel" and c.index and c.status == "Unknown" for c in checks):
        st.button("Retry missing EIA prices", on_click=book.retry)
    return {c.line_id: c for c in checks}


def detail(check):
    if check is None:
        return
    st.markdown(f"**{check.rule} · {check.status}**")
    st.text(check.calculation)
    if check.expected_cents is not None:
        st.caption(
            f"Printed rate {check.printed_rate} · Printed tons {check.printed_tons} · "
            f"Expected {money(check.expected_cents)} · Excess {money(check.excess_cents)} USD"
        )
    if isinstance(check.index, Index):
        st.markdown(
            f"[EIA source]({check.index.url}) · Release {check.index.release} · "
            f"Pulled {check.index.retrieved:%Y-%m-%d %H:%M UTC}"
        )
        st.caption(f"Snapshot {check.index.snapshot_id}")
