"""Pinned, data-only release. Never deserialize executable Python objects."""
from base64 import b64decode
import gzip
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

from PIL import Image
from pydantic import TypeAdapter

from barge.ingest.workbooks import Inputs
from barge.models import Document, Invoice, Page
from barge.rules.eia import Snapshot, IndexBook
from barge.ui.session import Base, ReviewSession
from barge.export.workbook import export

ROOT = Path(__file__).resolve().parents[3]
INPUTS = TypeAdapter(Inputs)
PAGES = TypeAdapter(tuple[Page, ...])
MAX_BYTES = 64 * 1024 * 1024


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(data):
    return sha256(data).hexdigest()


def application():
    files = [ROOT / f for f in ("app.py", "pyproject.toml", "uv.lock", "Dockerfile")]
    files += list((ROOT / "config").glob("*.toml")) + list((ROOT / "src/barge").rglob("*.py"))
    return digest(canonical({str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in files}))


def fingerprint(ledger):
    # Stable across removal of nonfinancial contact text from the invoice headers.
    rows = []
    for k, n in sorted(ledger.nodes.items()):
        ref = n.source
        source = (ref.digest, ref.page, ref.row, ref.box, ref.text) if ref else None
        rows.append(
            repr(
                (
                    k,
                    n.value,
                    n.unit,
                    n.children,
                    n.rule,
                    n.reason,
                    n.residual,
                    n.exact,
                    n.refs,
                    source,
                )
            )
        )
    return digest(canonical(rows))


def offline(base, snapshot):
    def unavailable():
        raise ValueError("An official observation is missing")

    s = ReviewSession(base, IndexBook(snapshot, unavailable))
    export(s)
    return s.ledger


def restore(data, pin):
    base, snapshot, _, _ = _verified(data, pin)
    return base, snapshot


def prepare_sessions(data, pin):
    base, snapshot, ledger, download = _verified(data, pin)

    def new_session():
        return ReviewSession(base, IndexBook(snapshot), prepared=(ledger, download))

    return new_session


def _verified(data, pin):
    if len(data) > MAX_BYTES or digest(data) != pin:
        raise ValueError("Baseline checksum mismatch")
    with gzip.GzipFile(fileobj=BytesIO(data)) as f:
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Baseline exceeds the decoded limit")
    obj = json.loads(raw)
    meta = obj["manifest"]
    payload = obj["payload"]
    if (
        meta["schema"] != 1
        or meta["app"] != application()
        or meta["content"] != digest(canonical(payload))
    ):
        raise ValueError("Wrong release or data")
    snapshot = Snapshot.from_bytes(canonical(payload["snapshot"]), meta["eia"])
    files = []
    for item in payload["files"]:
        inv = Invoice.model_validate_json(canonical(item["invoice"]))
        pages = PAGES.validate_json(canonical(item["pages"]), strict=True)
        images = tuple(b64decode(p, validate=True) for p in item["images"])
        if not pages or len(images) != len(pages):
            raise ValueError("Missing evidence")
        for image in images:
            with Image.open(BytesIO(image), formats=["PNG"]) as im:
                im.verify()
        doc = Document(inv.filename, inv.document_id, b"", pages, images)
        if meta["sources"]["invoices/" + doc.name] != doc.digest:
            raise ValueError("Source mismatch")
        for ref in [inv.total_source, *inv.header_sources, *(r.source for r in inv.lines)]:
            row = pages[ref.page - 1].rows[ref.row - 1]
            if (ref.digest, ref.words, ref.box, ref.text) != (
                doc.digest,
                row.words,
                row.box,
                row.text,
            ):
                raise ValueError("Evidence mismatch")
        files.append((doc, inv))
    template = b64decode(payload["template"], validate=True)
    if digest(template) != meta["sources"]["results_template.xlsx"]:
        raise ValueError("Template mismatch")
    base = Base(
        INPUTS.validate_json(canonical(payload["inputs"]), strict=True), tuple(files), template
    )

    def unavailable():
        raise ValueError("Missing pinned observation")

    initial = ReviewSession(base, IndexBook(snapshot, unavailable))
    export(initial)
    ledger = initial.ledger
    if (
        list(ledger.versions) != meta["policy"]
        or fingerprint(ledger) != meta["trace"]
        or ledger.revision != meta["revision"]
        or len(files) != len({d.digest for d, _ in files})
    ):
        raise ValueError("Release replay failed")
    return base, snapshot, ledger, initial.download
