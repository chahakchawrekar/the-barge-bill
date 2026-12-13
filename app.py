"""Local financial review. Browser additions never enter the shared baseline cache."""
from pathlib import Path
import os
import sys

sys.path.insert(0, str(Path(__file__).parent / "src"))
import streamlit as st
from barge.export.workbook import export
from barge.ui.session import ReviewSession, load_base
from barge.ui.pricing import index_book
from barge.ui.dashboard import overview, period, evidence, clear, action, raw
from barge.rules.eia import Missing, URL

st.set_page_config(
    page_title="The Barge Bill · Bayou Ridge",
    page_icon=":material/directions_boat:",
    layout="wide",
    initial_sidebar_state="collapsed",
)
st.html(
    """<style>
:root{color-scheme:light} .stApp{background:#f2f5f6;color:#142f3d;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;font-variant-numeric:tabular-nums}
header[data-testid=stHeader]{display:none!important;pointer-events:none!important} [data-testid=stToolbar]{display:none}
.stMainBlockContainer{max-width:1480px;padding:1.45rem 3.4rem 3rem}
.stMainBlockContainer [data-testid=stVerticalBlock]{gap:.68rem}
.stMainBlockContainer [data-testid=stHorizontalBlock]{gap:.82rem}
.stMainBlockContainer [data-testid=stVerticalBlockBorderWrapper],.st-key-clients,.st-key-disputes,.st-key-attention{background:white;border-color:#dae3e6;border-radius:14px}
h1,h2,h3{letter-spacing:-.035em;color:#142f3d} .stMainBlockContainer h3{font-size:1.16rem;padding:.12rem 0 .42rem}
[data-testid=stCaptionContainer] p{color:#506775;font-size:.8rem}
.stButton button,.stPopover button{border-color:#d8e2e5;color:#164150;border-radius:8px;background:#fff}
.stButton button:hover,.stPopover button:hover{border-color:#087869;color:#00665e;background:#eef9f6}
.stButton button p,.stPopover button p{font-weight:550;font-size:.88rem}
[class*="st-key-uploadpanel"] button[data-testid=stPopoverButton],button[kind=primary]{background:#046859!important;border-color:#046859!important;color:white!important}
.brand{display:flex;align-items:center;gap:12px}.brand b{display:block;font-size:1.75rem;line-height:1.23;letter-spacing:-1.1px}.brand small{display:block;font-weight:700;color:#33615f;letter-spacing:.17em;font-size:.66rem}
.meta{display:flex;gap:12px;align-items:center;color:#526875;font-size:.82rem;margin:2px 0 6px}.badge{background:#d8efe9;color:#075a4f;border-radius:20px;padding:4px 12px;font-weight:650}
div[class*="st-key-tile_"]{border:1px solid #d8e2e5;background:white;border-radius:14px;padding:14px 18px;box-shadow:0 2px 4px #16344904}
div[class*="st-key-tile_"] [data-testid=stVerticalBlock],div[class*="st-key-tile_"][data-testid=stVerticalBlock]{gap:.13rem}
div[class*="st-key-tile_"] button{justify-content:flex-start!important;padding:0!important;min-height:22px;border:0;background:transparent;color:#425e6b}
div[class*="st-key-tile_"] button:hover p{text-decoration:underline}
div[class*="st-key-value_"] button p{font-size:clamp(1.28rem,2.1vw,2.1rem);letter-spacing:-.045em;line-height:1.34;font-weight:710;color:#102f42}
.st-key-value_open button p{color:#aa401e!important}.st-key-value_unknown button p{color:#85591a!important}
.st-key-tile_clear{background:#123c45!important;border-color:#123c45!important}.st-key-tile_clear button p{color:white!important}
div[class*="st-key-sub_"] button p{font-weight:450;font-size:.81rem}
.st-key-quick button{background:transparent;border:none;min-height:26px;padding:0 8px;color:#385567}
.st-key-clients button,.st-key-disputes button{background:#f4f8f9;border:1px solid transparent;min-height:33px;padding:4px 6px}
.st-key-clients button p,.st-key-disputes button p{font-variant-numeric:tabular-nums;color:#05685e;font-size:.89rem}
.st-key-clients button:hover,.st-key-disputes button:hover{border-color:#549e94;background:#ebf6f4}
.st-key-clients [data-testid=stCaptionContainer] p,.st-key-disputes [data-testid=stCaptionContainer] p{font-size:.78rem}
.st-key-clients [data-testid=stVerticalBlock],.st-key-disputes [data-testid=stVerticalBlock]{gap:.48rem}
.st-key-attention button[kind=tertiary]{background:transparent;text-align:left;justify-content:flex-start;padding:0;border:0}
.st-key-attention button[kind=tertiary] p{font-weight:400;font-size:.87rem}
.st-key-attention button[kind=tertiary]:hover{text-decoration:underline}
.st-key-clients [data-testid=stHorizontalBlock]>div:not(:first-child) [data-testid=stCaptionContainer] p{text-align:center}
.evidence-text{background:#ffefc2;padding:.55rem;font-size:.84rem}
@media(max-width:1100px){.stMainBlockContainer{padding:1.2rem}.st-key-clients button p,.st-key-disputes button p{font-size:.77rem}}
</style>"""
)
S = st.session_state


@st.cache_resource(show_spinner=False)
def trusted(root, fingerprint):
    return load_base(Path(root))


def initialize():
    if os.getenv("BASELINE_SHA256"):
        from barge.release import new_session

        S.pin_missing = False
        return new_session()
    root = os.getenv("BARGE_SOURCE_DIR")
    base = None
    if root:
        folder = Path(root)
        paths = sorted(p for p in folder.rglob("*") if p.is_file())
        base = trusted(
            root, tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in paths)
        )
    return ReviewSession(base, index_book())


def queue():
    if os.getenv("BASELINE_SHA256"):
        from barge.release import permit_upload

        if not permit_upload():
            S.upload_warning = "Upload capacity reached. Try again shortly."
            S.epoch += 1
            return
    batch = S["upload" + str(S.epoch)]
    if len(batch) > 50 or sum(f.size for f in batch) > 100 * 1024**2:
        S.upload_warning = (
            "Choose up to 50 files totaling at most 100 MB. Previous revision retained."
        )
    else:
        S.pending_files = [(f.name, f.getvalue()) for f in batch]
    S.epoch += 1


def command(name, arg=None):
    S.request = (name, arg)
    clear()


def reset(mode):
    S.epoch += 1
    S.pop("pending_files", None)
    S.pop("search_actions", None)
    S.pop("action_category", None)
    S.choices = {}
    S.pop("sort_order", None)
    command("reset", mode)


@st.dialog("Discard this session’s uploads?")
def confirm(mode):
    st.write(
        "This clears your added PDFs and results. The original baseline and other sessions stay unchanged."
    )
    a, b = st.columns(2)
    if a.button("Cancel", width="stretch"):
        st.rerun()
    if b.button("Discard uploads", type="primary", width="stretch"):
        reset(mode)
        st.rerun()


if "review_session" not in S:
    S.epoch = 0
    S.trail = ()
    with st.spinner("Verifying original invoices and contract evidence…"):
        try:
            S.review_session = initialize()
        except Exception:
            st.error(
                "Could not verify the baseline. Check the local source directory and OCR installation."
            )
            if st.button("Retry baseline"):
                st.rerun()
            st.stop()
session = S.review_session
status = st.empty()
if "upload_warning" in S:
    status.error(S.pop("upload_warning"))
files = S.pop("pending_files", None)
request = S.pop("request", None)
if files or request:
    clear()

    def progress(i, n, name):
        status.progress(
            (i - 1) / n,
            text=f"Checking PDF {i} of {n} · {name} · Previous results shown until checks finish",
        )

    try:
        status.info(
            "Updating the review. Previous results remain in place until validation finishes."
        )
        if files:
            session.add(files, progress)
        elif request[0] == "reset":
            session.reset(request[1])
        elif request[0] == "retry":
            session.add([], progress, retry=request[1])
        elif request[0] == "dismiss":
            session.dismiss(request[1])
        else:
            session.refresh()
        S.period_filter = ""
        status.empty()
    except Exception as exc:
        status.error(
            (str(exc) if isinstance(exc, ValueError) else "Unable to verify these changes.")
            + " Previous revision retained."
        )

title, month, upload, scenario, download = st.columns(
    [2.8, 1.3, 1.25, 1.4, 1.35], vertical_alignment="center"
)
with title:
    st.html(
        """<div class="brand"><img width="48" height="48" alt="" src="data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHdpZHRoPSI0OSIgaGVpZ2h0PSI0OSIgdmlld0JveD0iMCAwIDUwIDUwIiBhcmlhLWhpZGRlbj0idHJ1ZSI+PHJlY3Qgd2lkdGg9IjUwIiBoZWlnaHQ9IjUwIiByeD0iMTMiIGZpbGw9IiMxMjNjNDUiLz48cGF0aCBkPSJNOCAyNWgzNGwtNiA4SDE0WiIgZmlsbD0iI2ZmZiIvPjxwYXRoIGQ9Ik0xMyAxOGg4djVoLTh6bTEwIDBoOHY1aC04em0xMC01aDV2MTBoLTV6IiBmaWxsPSIjOGRkN2M2Ii8+PHBhdGggZD0iTTEwIDM3cTUtNCAxMCAwdDEwIDB0MTAgMCIgZmlsbD0ibm9uZSIgc3Ryb2tlPSIjOGRkN2M2IiBzdHJva2Utd2lkdGg9IjIiLz48L3N2Zz4="><div><small>BAYOU RIDGE GROUP</small><b>The Barge Bill</b></div></div>"""
    )
with month:
    p = st.selectbox(
        "Invoice period",
        ["", *sorted(session.ledger.by_month)],
        format_func=period,
        key="period_filter",
        label_visibility="collapsed",
    )
with upload:
    with st.popover(
        "Upload PDFs", icon=":material/upload:", width="stretch", key="uploadpanel" + str(S.epoch)
    ):
        st.file_uploader(
            "Add invoice PDFs",
            type=["pdf"],
            accept_multiple_files=True,
            key="upload" + str(S.epoch),
            on_change=queue,
            max_upload_size=20,
        )
        st.caption(
            "Processing starts automatically. Up to 50 session files, 20 MB each and 100 MB combined. Refreshing or reconnecting may clear uploads."
        )
with scenario:
    mode = "demo" if session.mode == "baseline" or not session.base else "baseline"
    label = (
        ("Empty demo" if session.base else "Clear uploads")
        if mode == "demo"
        else "Restore baseline"
    )
    if st.button(label, width="stretch", icon=":material/restart_alt:"):
        if session.dirty:
            confirm(mode)
        else:
            reset(mode)
            st.rerun()

preview = session.mode == "demo" or session.dirty
scope = "June–August 2026 disputes and client billing, plus all review problems. Period filters affect only the dashboard."
with download:
    if session.ledger.coverage.empty:
        st.button(
            "Export preview",
            disabled=True,
            help="Empty demo. Upload a PDF to preview results.",
            width="stretch",
        )
    elif session.blocked:
        st.button(
            "Export paused",
            disabled=True,
            help="Resolve incomplete calculations or rejected uploads before export.",
            width="stretch",
        )
    else:
        try:
            data = export(session)
        except ValueError as exc:
            st.error(str(exc))
        else:
            st.download_button(
                "Export preview" if preview else "Export results",
                data,
                file_name="results_template.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                on_click="ignore",
                icon=":material/download:",
                width="stretch",
                help=scope,
                key=f"export_{session.generation}",
            )
vintage = session.book.snapshots[0] if session.book.snapshots else None
badge = ("Baseline" if session.mode == "baseline" else "Demo") + (
    " + uploads" if session.dirty else ""
)
st.html(
    f'<div class="meta"><span class="badge">{badge}</span> Pelican River Towing &nbsp; / &nbsp; USD &nbsp; / &nbsp; Invoice month &nbsp; / &nbsp; EIA {vintage.release if vintage else "unavailable"}</div>'
)
if preview or p:
    st.caption(("Preview only. " if preview else "") + scope)
if session.results:
    if len(session.results) > 5:
        st.caption(
            "File history and individual results are available below. Open Upload results to inspect or retry a file."
        )
    with st.expander("Upload results", expanded=len(session.results) <= 5):
        if session.mode == "baseline" and st.button("Restore baseline"):
            confirm("baseline")
        for i, r in reversed(list(enumerate(session.results))):
            a, b, c = st.columns([1, 3, 1], vertical_alignment="center")
            a.text(r.status)
            inv = session.invoices.get(r.digest)
            b.text(f"{r.name} · {r.message}" + (f" · {inv.invoice_date:%b %Y}" if inv else ""))
            with c:
                if r.digest:
                    action("Inspect", "uploaded" + str(i), raw, r.digest, r.page, r.row)
                if r.status in ("Review", "Rejected"):
                    action("Retry", "retry" + str(i), command, "retry", i)
                    action("Dismiss file", "dismiss" + str(i), command, "dismiss", i)
if any(
    isinstance(getattr(r.check, "index", None), Missing) for r in session.ledger.vendor.rows
) or any(isinstance(m.index, Missing) for m in session.ledger.clients.months):
    st.button("Retry missing diesel prices", on_click=command, args=("refresh",))
overview(session, p)
if S.trail:
    evidence(session)
