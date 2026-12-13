"""Vendor idle charges before settlement."""
import streamlit as st
from barge.reconcile.problems import money
from barge.rules.time import CONFIG, DEMURRAGE, STORAGE
from barge.rules.vendor import IdleCheck
from barge.ui.pricing import select_source


def idle(ledger):
    checks = [r.check for r in ledger.vendor.rows if isinstance(r.check, IdleCheck)]
    if not checks:
        return {}
    st.subheader("Demurrage and storage")
    known = sum(c.clock is not None for c in checks)
    if ledger.vendor.partial or known < len(checks):
        st.warning("Partial results. Unverified rows are excluded from the amounts below.")
    cols = st.columns(3)
    cols[0].metric("Excess billed · USD", money(ledger.trace("idle_excess").value))
    cols[1].metric("Placement hold · USD", money(ledger.trace("idle_hold").value))
    cols[2].metric("Charges to inspect", sum(c.status != "Accept" for c in checks))
    st.caption(
        f"{known} idle rows checked · {len(checks)-known} unverified · Before duplicate and credit settlement. Select a charge to inspect its clock."
    )
    for c in checks:
        if c.status == "Accept":
            continue
        left, right = st.columns([1, 3])
        left.button(
            f"Open {c.number} · {c.ordinal}",
            key="idle" + c.line_id,
            on_click=select_source,
            args=(c,),
            width="stretch",
        )
        right.markdown(
            f"**{c.barge} · {c.status}** · {', '.join(c.flags)}  \nBilled {money(c.requested_cents)} · Expected {money(c.expected_cents)} · Excess {money(c.excess_cents)} USD"
        )
    with st.expander("All idle calculations"):
        st.caption(f'{CONFIG["source"]} · {checks[0].policy_version} · {checks[0].policy_hash}')
        st.dataframe(
            [
                {
                    "Invoice": c.number,
                    "Row": c.ordinal,
                    "Barge": c.barge,
                    "Charge": c.kind,
                    "Decision": c.status,
                    "Printed days": getattr(c.line, "net_days", getattr(c.line, "days", None)),
                    "Paid days": c.clock.paid if c.clock else None,
                    "Billed": money(c.requested_cents),
                    "Expected": money(c.expected_cents),
                    "Excess": money(c.excess_cents),
                    "Held": money(c.hold_cents),
                    "Reason": ", ".join(c.flags),
                }
                for c in checks
            ],
            hide_index=True,
            width="stretch",
        )
    return {c.line_id: c for c in checks}


def detail(c):
    if c is None:
        return
    storage = c.kind == "storage"
    st.markdown(
        f"**{'V4' if storage else 'V3'} · {c.status}** · {', '.join(c.flags) or 'Matches clock'}"
    )
    if not c.clock:
        return
    rate = STORAGE if storage else DEMURRAGE
    if not storage:
        origin = sum(u.phase == "Origin" for u in c.clock.units)
        st.caption(f"{origin} origin + {c.clock.days-origin} destination days · Transit excluded")
        for u in c.clock.units:
            if u.holiday:
                st.text(f"{u.start:%F} · {u.reason} · {u.before} free days remaining")
    st.text(f"{c.clock.paid} paid days × {rate:.2f} = {money(c.expected_cents)} USD")
    if c.alternative:
        st.warning(
            f"Hold {money(c.hold_cents)} USD pending the terminal record. Fleet out {c.line.fleet_out:%F %R} conflicts with dock placement {c.placement.destination_placed:%F %R}. "
            f"{c.alternative.days} days at the alternate placement would cost {money(c.alternative.cents)} USD, a difference of {money(c.expected_cents-c.alternative.cents)} USD."
        )
        st.button("Open matching placement", on_click=select_source, args=(c.placement,))
    with st.expander("Day-by-day calculation"):
        if not c.clock.units:
            st.caption("Zero elapsed time.")
        else:
            st.dataframe(
                [
                    {
                        "End point": u.phase,
                        "Start": u.start.strftime("%Y-%m-%d %H:%M"),
                        "Stop": u.end.strftime("%Y-%m-%d %H:%M"),
                        "Free before": u.before,
                        "Free after": u.after,
                        "Rule": u.reason,
                        "USD": money(u.cents),
                    }
                    for u in c.clock.units
                ],
                hide_index=True,
                width="stretch",
            )
