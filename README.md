# The Barge Bill

Review towing invoices, compare each charge with contract terms and follow an amount back to a page or an accounting record. The dashboard separates open vendor disputes, missing evidence, payment holds and client billing. A missing PDF contributes no verified payable amount or client cost.

## How a review works

- **Evidence.** The parser keeps PDF coordinates and signed amounts. Tesseract runs locally on scans, with a second read at another resolution. Low-confidence fields go to review.
- **Reconciliation.** Printed invoice identity links service lines to accounting evidence. Duplicate copies and credit memos are resolved before calculating the amount due.
- **Contract terms.** Versioned configuration drives tonnage minimums, dated fuel adjustments, idle time, notice eligibility, markup and cumulative caps. Currency uses integer cents and decimal arithmetic.
- **Audit trail.** The dashboard and three-sheet workbook share one revision. Follow a metric to its underlying lines or missing-document record. Export checks the saved values against that revision.

The source repository contains synthetic tests and operator utilities. The original assessment, verified data, generated workbooks and private acceptance checks stay outside this repository.

## Local demo

Install Python 3.12, uv, and Tesseract 5 with English language data. Keep the repository root as the working directory.

```sh
uv sync --locked
uv run --locked pytest -q tests/unit
uv run --locked streamlit run app.py --server.address=127.0.0.1 --server.headless=true --server.maxUploadSize=20
```

A source-only checkout starts with no assessment records. Upload a supported PDF to test ingestion. A trusted baseline supplies the template, accounting records, notices and a verified monthly EIA snapshot. Without that evidence some checks and downloads are unavailable. PDF extraction and OCR run locally. Missing diesel months can trigger a request for public EIA data. No invoice is sent to the index provider.

## Review a configured run

1. Open a total, select the invoice and inspect the highlighted source row. Missing originals lead to accounting evidence. Back preserves the selection.
2. Upload one or more PDFs. Repeated copies count once. Review rejected files before exporting. The period filter changes the dashboard view. The workbook keeps the template period.
3. Use **Export results** on the clean baseline. The workbook contains open dispute lines, client adjustments and accounting actions. Updated sessions produce a labeled preview. Unresolved material calculations block export.
4. **Empty demo** clears invoice and accounting activity in this session. Confirm before discarding uploads. Reloads, disconnections and restarts may clear changes.

The release image verifies a separately supplied immutable artifact before listening. It has no seed interface. See [Operations](docs/operations.md) for configuration, health checks and recovery. Keep real documents, baseline artifacts and private tests outside distributed source.
