"""Session-owned additions. Only immutable trusted inputs may be shared across visitors."""
from dataclasses import dataclass
from pathlib import Path
from barge.ingest.files import validate_batch, validate_file
from barge.ingest.pages import extract
from barge.ingest.parse import parse
from barge.ingest.validate import Review
from barge.ingest.workbooks import Inputs, load_inputs
from barge.ledger.aggregate import aggregate
from barge.models import Document, Invoice
from barge.reconcile.identity import reconcile
from barge.rules.eia import IndexBook


@dataclass(frozen=True)
class Base:
    inputs: Inputs
    files: tuple[tuple[Document, Invoice], ...]
    template: bytes = b""


@dataclass(frozen=True)
class Result:
    name: str
    status: str
    message: str
    digest: str = ""
    page: int = 1
    row: int = 1
    failed: bytes = b""


def read(name, data):
    doc = extract(name, data)
    return doc, parse(doc)


def load_base(root: Path):
    files = sorted((root / "invoices").glob("*.pdf"))
    if not files or any(p.is_symlink() for p in files):
        raise ValueError("Baseline evidence is missing or linked")
    validate_batch([p.stat().st_size for p in files])
    template = root / "results_template.xlsx"
    data = template.read_bytes() if template.is_file() and not template.is_symlink() else b""
    return Base(load_inputs(root), tuple(read(p.name, p.read_bytes()) for p in files), data)


class ReviewSession:
    def __init__(self, base, book, *, prepared=None):
        self.base = base
        self.book = book
        self.generation = 0
        if prepared is None:
            self.reset("baseline" if base else "demo")
        else:
            ledger, download = prepared
            self._commit(
                "baseline",
                {d.digest: d for d, _ in base.files},
                {d.digest: i for d, i in base.files},
                (),
                ledger,
            )
            self.download = download

    def _calculate(self, mode, invoices, partial=False):
        inputs = (
            self.base.inputs
            if mode == "baseline"
            else Inputs(notices=self.base.inputs.notices if self.base else ())
        )
        return aggregate(
            reconcile(inputs, invoices.values()),
            self.book,
            partial=partial,
            notices_available=self.base is not None,
        )

    def _commit(self, mode, documents, invoices, results, ledger):
        self.mode, self.documents, self.invoices, self.results, self.ledger = (
            mode,
            documents,
            invoices,
            results,
            ledger,
        )
        self.download = None
        self.generation += 1

    def reset(self, mode):
        if mode not in ("demo", "baseline") or mode == "baseline" and not self.base:
            raise ValueError("Baseline unavailable")
        files = self.base.files if mode == "baseline" else ()
        docs = {d.digest: d for d, _ in files}
        invoices = {d.digest: i for d, i in files}
        self._commit(mode, docs, invoices, (), self._calculate(mode, invoices))

    @property
    def dirty(self):
        return bool(self.results)

    @property
    def blocked(self):
        return self.ledger.coverage.partial or any(
            r.status in ("Rejected", "Review") for r in self.results
        )

    def refresh(self):
        self.book.retry()
        self._commit(
            self.mode,
            self.documents,
            self.invoices,
            self.results,
            self._calculate(
                self.mode,
                self.invoices,
                any(r.status in ("Rejected", "Review") for r in self.results),
            ),
        )

    def add(self, batch, progress=lambda i, n, name: None, *, retry=None):
        prior = list(self.results)
        docs = self.documents.copy()
        invoices = self.invoices.copy()
        if retry is not None:
            old = prior.pop(retry)
            if old.status not in ("Rejected", "Review"):
                raise ValueError("Only failed files can be retried")
            data = old.failed if old.status == "Rejected" else docs.pop(old.digest).data
            batch = [(old.name, data)]
        validate_batch([len(data) for _, data in batch])

        def retained(r):
            if r.status in ("Review", "Added", "Alias", "Conflict"):
                return len(docs[r.digest].data)
            return len(r.failed)

        validate_batch([retained(r) for r in prior] + [len(data) for _, data in batch])
        changed = False
        for i, (name, data) in enumerate(batch, 1):
            progress(i, len(batch), name)
            doc = None
            try:
                digest = validate_file(name, data)
                if digest in docs:
                    prior.append(Result(name, "Duplicate", "Already included once", digest))
                    continue
                doc = extract(name, data)
                invoice = parse(doc)
            except Review as error:
                docs[digest] = doc
                prior.append(
                    Result(
                        name, "Review", str(error), digest, error.source.page, error.source.row
                    )
                )
            except Exception as error:
                msg = (
                    str(error)
                    if isinstance(error, ValueError)
                    else "Cannot read PDF. Try a flattened copy."
                )
                prior.append(Result(name, "Rejected", msg, failed=data))
            else:
                docs[digest] = doc
                invoices[digest] = invoice
                changed = True
                prior.append(Result(name, "Added", invoice.number, digest))
        ledger = self.ledger
        if changed:
            ledger = self._calculate(
                self.mode, invoices, any(r.status in ("Rejected", "Review") for r in prior)
            )
            # Equal typed versions can have different file hashes.
            canonical = {e.doc.document_id for e in ledger.report.entries if e.doc}
            for i, r in enumerate(prior):
                if r.status == "Added" and r.digest not in canonical:
                    matches = [
                        e
                        for e in ledger.report.entries
                        if any(d.document_id == r.digest for d in e.versions)
                    ]
                    if matches and not matches[0].doc:
                        prior[i] = Result(
                            r.name, "Conflict", r.message + " · conflicting versions", r.digest
                        )
                    elif matches:
                        prior[i] = Result(
                            r.name, "Alias", r.message + " · counted once", r.digest
                        )
        self._commit(self.mode, docs, invoices, tuple(prior), ledger)

    def dismiss(self, index):
        failed = self.results[index]
        if failed.status not in ("Rejected", "Review"):
            raise ValueError("Only excluded files can be dismissed")
        documents = self.documents.copy()
        if failed.digest:
            documents.pop(failed.digest)
        results = tuple(
            r
            for i, r in enumerate(self.results)
            if i != index and not (failed.digest and r.digest == failed.digest)
        )
        ledger = self._calculate(
            self.mode, self.invoices, any(r.status in ("Rejected", "Review") for r in results)
        )
        self._commit(self.mode, documents, self.invoices, results, ledger)
