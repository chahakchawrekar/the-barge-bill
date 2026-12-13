"""Private only. Run as a loopback Streamlit app or a clean independent CLI replay."""
import os
from pathlib import Path
from base64 import b64encode
import gzip, json
from io import BytesIO
from dataclasses import replace
from PIL import Image
from barge.ingest.pages import render
from barge.models import Row, Word
from barge.ingest.workbooks import load_inputs
from barge.ledger.baseline import (
    INPUTS,
    PAGES,
    application,
    canonical,
    digest,
    fingerprint,
    offline,
    restore,
)
from barge.ui.session import Base, load_base, ReviewSession
from barge.rules.eia import load_pin, IndexBook


def display(doc, inv):
    pages = []
    images = []
    for page in doc.pages:
        original = render(doc.data, page.number, page.turns, dpi=150)
        image = Image.new("RGB", original.size, "white")
        rows = []
        body = False
        for r in page.rows:
            if r.text.startswith("Contract No."):
                body = True
            words = r.words
            if not body:
                if r.text.startswith(inv.vendor):
                    words = words[: len(inv.vendor.split())]
                elif "Date:" in r.text:
                    words = words[next(i for i, w in enumerate(words) if w.text == "Date:") :]
                elif not (r.text.startswith("Type:") or "Number:" in r.text):
                    rows.append(Row(r.ordinal, (Word("[Hidden]", r.box),)))
                    continue
            row = Row(r.ordinal, words)
            rows.append(row)
            a, b, c, d = row.box.pixels(*image.size)
            box = (
                max(0, a - 2),
                max(0, b - 2),
                min(image.width, c + 2),
                min(image.height, d + 2),
            )
            image.paste(original.crop(box), box)
        if not body:
            raise ValueError("Unreviewed page layout")
        pages.append(replace(page, rows=tuple(rows)))
        out = BytesIO()
        # Preserve every page coordinate. Use bilevel copies for the reviewed black-on-white layout.
        image.convert("L").point(lambda x: 255 if x > 185 else 0, mode="1").save(
            out, format="PNG", optimize=True
        )
        images.append(out.getvalue())
    refs = []
    for ref in inv.header_sources:
        r = pages[ref.page - 1].rows[ref.row - 1]
        refs.append(ref.model_copy(update=dict(words=r.words, text=r.text, box=r.box)))
    return replace(doc, data=b"", pages=tuple(pages), images=tuple(images)), inv.model_copy(
        update=dict(header_sources=tuple(refs))
    )


def freeze(root, base):
    snapshot = load_pin(Path("private/snapshots"))
    sources = {
        p.relative_to(root).as_posix(): digest(p.read_bytes())
        for p in root.rglob("*")
        if p.is_file() and not p.name.startswith(".")
    }
    expected = {
        k: v
        for k, v in sources.items()
        if k.startswith("invoices/") and k.lower().endswith(".pdf")
    }
    if not expected or {"invoices/" + d.name: d.digest for d, _ in base.files} != expected:
        raise ValueError("Upload the complete unmodified source set")
    original = offline(base, snapshot)
    clean = replace(
        base, files=tuple(display(d, i) for d, i in sorted(base.files, key=lambda x: x[0].name))
    )
    ledger = offline(clean, snapshot)
    if fingerprint(ledger) != fingerprint(original):
        raise ValueError("Redaction changed a trace")
    payload = dict(
        inputs=INPUTS.dump_python(clean.inputs, mode="json"),
        snapshot=json.loads(snapshot.bundle()),
        template=b64encode(clean.template).decode(),
        files=[
            dict(
                invoice=i.model_dump(mode="json"),
                pages=PAGES.dump_python(d.pages, mode="json"),
                images=[b64encode(im).decode() for im in d.images],
            )
            for d, i in clean.files
        ],
    )
    meta = dict(
        schema=1,
        sources=sources,
        policy=ledger.versions,
        app=application(),
        content=digest(canonical(payload)),
        trace=fingerprint(ledger),
        revision=ledger.revision,
        eia=snapshot.id,
    )
    return gzip.compress(
        canonical(dict(manifest=meta, payload=payload)), compresslevel=9, mtime=0
    )


def main():
    import streamlit as st

    root = Path(os.environ["BARGE_SOURCE_DIR"])
    out = Path("private/M11")
    if not st.runtime.exists():
        data = freeze(root, load_base(root))
        restore(data, digest(data))
        if data != (out / "baseline.gz").read_bytes():
            raise ValueError("Browser and direct replay differ")
        encoded = b64encode(data)
        if len(encoded) > 1_000_000:
            raise ValueError("Private evidence exceeds the free deployment secret limit")
        # Stay below the Docker builder's individual secret limit.
        split = (len(encoded) // 8) * 4
        for n, chunk in enumerate((encoded[:split], encoded[split:]), 1):
            (out / f"baseline.{n}.b64").write_bytes(chunk)
        (out / "baseline.sha256").write_text(digest(data) + "\n")
        print("Independent replay passed", digest(data))
        return
    st.title("Private baseline verification")
    uploads = st.file_uploader("Upload source set", type=["pdf"], accept_multiple_files=True)
    if uploads:
        base = Base(load_inputs(root), (), (root / "results_template.xlsx").read_bytes())
        s = ReviewSession(base, IndexBook(load_pin(Path("private/snapshots"))))
        progress = st.progress(0)
        s.add(
            [(f.name, f.getvalue()) for f in uploads], lambda i, n, name: progress.progress(i / n)
        )
        if any(r.status != "Added" for r in s.results):
            st.error("Resolve duplicate or invalid files")
            return
        data = freeze(
            root, replace(base, files=tuple((d, s.invoices[k]) for k, d in s.documents.items()))
        )
        restore(data, digest(data))
        (out / "baseline.gz").write_bytes(data)
        st.success("Verified browser baseline")
        st.text(digest(data))


if __name__ == "__main__":
    main()
