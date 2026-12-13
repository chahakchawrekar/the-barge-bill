from PIL import ImageDraw


def crop(image, box, padding=5):
    x, y, r, b = box.pixels(*image.size)
    return image.crop(
        (
            max(0, x - padding),
            max(0, y - padding),
            min(image.width, r + padding),
            min(image.height, b + padding),
        )
    )


def highlight(image, box):
    marked = image.copy()
    x, y, r, b = box.pixels(*image.size)
    draw = ImageDraw.Draw(marked, "RGBA")
    draw.rectangle(
        (x - 5, y - 3, r + 5, b + 3), fill=(255, 201, 0, 70), outline=(180, 92, 0, 255), width=2
    )
    return marked


def image_html(image, label, compact=False):
    """Embed evidence directly in the session instead of a shared media URL."""
    from base64 import b64encode
    from io import BytesIO

    buffer = BytesIO()
    image.save(buffer, format="PNG")
    encoded = b64encode(buffer.getvalue()).decode("ascii")
    style = "max-height:75px;object-fit:contain;object-position:left;" if compact else ""
    return (
        f'<img alt="{label}" style="width:100%;background:white;{style}" '
        f'src="data:image/png;base64,{encoded}">'
    )


def original(document, *, zoom_key="proof"):
    """Render the original page and crop entirely inside the requesting session."""
    from html import escape
    import streamlit as st
    from barge.ingest.pages import render

    digest = document.digest
    state = st.session_state
    page_key = "page" + digest
    page_number = st.selectbox("Page", range(1, len(document.pages) + 1), key=page_key)
    page = document.pages[page_number - 1]
    scope = f"{digest}:{page_number}"
    choices = state.setdefault("choices", {})
    selected = choices.setdefault(scope, 1)
    if not page.rows:
        st.warning("No readable rows on this page.")
        return
    row = page.rows[selected - 1]
    zoom = st.radio("Zoom", ["Fit page", "150%", "200%"], horizontal=True, key=zoom_key)
    if document.images:
        from PIL import Image
        from io import BytesIO
        image = Image.open(BytesIO(document.images[page_number - 1])).convert("RGB")
        st.caption("Baseline evidence · contact details removed")
    else:
        image = render(document.data, page_number, page.turns, dpi=170)
    full = image_html(highlight(image, row.box), "Highlighted invoice page")
    detail = image_html(crop(image, row.box, padding=2), "Selected line", compact=True)
    width = {"Fit page": 100, "150%": 150, "200%": 200}[zoom]
    st.caption(f"{document.name} · Page {page_number} · Line {selected} · {page.method}")
    st.html(
        f'<div>{detail}<p class="evidence-text">{escape(row.text)}</p><div style="overflow:auto;max-height:52vh;border:1px solid #ccd9dc"><div style="width:{width}%">{full}</div></div></div>'
    )
    if page.method == "OCR":
        st.caption(
            f"Local OCR · Minimum word confidence {min(w.confidence for w in row.words):.0f}%"
        )
    with st.expander("Find another line"):
        query = st.text_input("Find on this page", key="query" + scope)
        order = st.selectbox("Line order", ["Page order", "Text A–Z", "Text Z–A"])
        rows = [r for r in page.rows if query.casefold() in r.text.casefold()]
        if order != "Page order":
            rows.sort(key=lambda x: x.text.casefold(), reverse=order == "Text Z–A")
        with st.container(height=260):
            for r in rows:
                st.button(
                    f"{r.ordinal:02d}  {r.text}",
                    key=f"row:{scope}:{r.ordinal}",
                    width="stretch",
                    on_click=choices.__setitem__,
                    args=(scope, r.ordinal),
                )


def document_detail(session):
    import streamlit as st
    from barge.ui import pricing, idle, recovery, settlement
    from barge.reconcile.problems import money

    state = st.session_state
    digest = state.document
    document = session.documents[digest]
    invoice = session.invoices.get(digest)
    page = state.get("page" + digest, 1)
    selected = state.choices.get(f"{digest}:{page}", 1)
    ledger = session.ledger
    left, right = st.columns([4, 6], gap="large")
    with left:
        if not invoice:
            st.warning("Unverified document. This file is excluded from the totals.")
            for r in session.results:
                if r.digest == digest:
                    st.text(r.message)
        else:
            st.subheader(invoice.number)
            st.caption(
                f"{invoice.invoice_date:%d %b %Y} · Contract {invoice.contract} · {invoice.kind.title()}"
            )
            line = next(
                (r for r in invoice.lines if (r.source.page, r.source.row) == (page, selected)),
                None,
            )
            if line:
                st.text(
                    f"Row {line.ordinal} · {line.barge or 'Memo'} · Billed {money(line.billed_cents)} USD"
                )
                r = ledger.decisions.get(line.id)
                if r:
                    settlement.detail(ledger.decisions, line.id)
                    if line.kind in ("freight", "fuel"):
                        pricing.detail(r.check)
                    if line.kind in ("storage", "demurrage"):
                        idle.detail(r.check)
                    recovery.detail(ledger.clients, line.id)
                else:
                    st.warning(
                        "This version is not a separate payable charge. Check matching and conflicting versions."
                    )
            else:
                st.caption("Select a charge below to see its contract calculation.")
            with st.container(height=225, border=False):
                for row in invoice.lines:
                    st.button(
                        f"Charge {row.ordinal} · {row.barge or 'Credit'} · {row.kind} · {money(row.billed_cents)}",
                        key="charge" + row.id,
                        on_click=pricing.select_source,
                        args=(row,),
                        width="stretch",
                    )
    with right:
        original(document)
