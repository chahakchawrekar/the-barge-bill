"""Operator checks. Keep private inputs and browser controls off the application image."""
import argparse
from pathlib import Path
from time import perf_counter
from urllib.parse import urlsplit
from io import BytesIO
from decimal import Decimal
import os
from openpyxl import load_workbook
import requests
from playwright.sync_api import sync_playwright, expect
from barge.ledger.baseline import restore, offline, fingerprint
from barge.export.workbook import build


def values(data):
    return [list(sheet.values) for sheet in load_workbook(BytesIO(data))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--folder", type=Path, default=Path("private/M11"))
    ap.add_argument(
        "--benchmark", action="store_true", help="Use private fixtures on loopback only"
    )
    ap.add_argument("--monitor", action="store_true", help="Read-only populated dashboard check")
    args = ap.parse_args()
    url = args.url.rstrip("/")
    local = urlsplit(url).hostname == "127.0.0.1"
    if not local and (args.benchmark or not url.startswith("https://")):
        raise ValueError("Remote checks require HTTPS and may never upload private test files")
    base, snapshot = restore(
        (args.folder / "baseline.gz").read_bytes(),
        (args.folder / "baseline.sha256").read_text().strip(),
    )
    ledger = offline(base, snapshot)
    expected = values(build(ledger, base.template))
    assert (
        requests.get(url + "/_stcore/health", timeout=5, allow_redirects=False).text.strip()
        == "ok"
    )
    print("Verified", ledger.revision, fingerprint(ledger), flush=True)
    with sync_playwright() as api:
        browser = api.chromium.launch(channel="chrome")
        expect.set_options(timeout=25000)
        times = {"start": [], "text": [], "scan": []}
        for n in range(10 if args.benchmark else 1):
            page = browser.new_page()

            def button(label):
                return page.get_by_role("button", name=label, exact=True).first

            def seen(text):
                expect(page.get_by_text(text, exact=False).first).to_be_visible()

            t = perf_counter()
            page.goto(url, wait_until="domcontentloaded")
            for key in ["billed", "open", "clear", "client_ready"]:
                seen(f"{Decimal(ledger.trace(key).value)/100:,.2f}")
            times["start"].append(perf_counter() - t)
            expect(page.locator("meta[name=robots]")).to_have_attribute(
                "content", "noindex,nofollow,noarchive"
            )
            if not args.monitor and n == 0:
                with page.expect_download() as event:
                    button("Export results").click()
                assert values(event.value.path().read_bytes()) == expected
                first = next(r for r in ledger.vendor.rows if r.open)
                button(first.number).click()
                modal = page.get_by_role("dialog")
                modal.get_by_role(
                    "button", name=f"Row {first.line.ordinal} ·", exact=False
                ).first.click()
                expect(modal.get_by_alt_text("Highlighted invoice page")).to_be_visible()
                expect(modal.locator(".evidence-text")).to_contain_text(first.line.barge)
                modal.get_by_role("button", name="Return to dashboard").first.click()
                expect(modal).to_have_count(0)
                print("Workbook and source trace verified", flush=True)
            if args.benchmark:
                root = Path(os.environ["BARGE_SOURCE_DIR"])
                button("Empty demo").click()
                seen("No invoices yet")
                for label, method in [("text", "Native"), ("scan", "OCR")]:
                    doc, inv = next((d, i) for d, i in base.files if d.pages[0].method == method)
                    button("Upload PDFs").click()
                    widget = page.locator("input[type=file]")
                    widget.wait_for(state="attached")
                    start = perf_counter()
                    widget.set_input_files(str(root / "invoices" / doc.name))
                    seen(inv.number)
                    seen("Charge lines · " + str(len(inv.lines)))
                    times[label].append(perf_counter() - start)
                    page.keyboard.press("Escape")
                    if label == "text":
                        button("Restore baseline").click()
                        button("Discard uploads").click()
                        button("Empty demo").click()
                        seen("No invoices yet")
                    elif n == 0:
                        button("Inspect").click()
                        seen("Local OCR")
                        page.get_by_role("dialog").get_by_role(
                            "button", name="Charge 2 ·", exact=False
                        ).click()
                        expect(page.locator(".evidence-text")).to_contain_text(inv.lines[1].barge)
                print(n + 1, {k: round(v[-1], 3) for k, v in times.items()}, flush=True)
            page.close()
        browser.close()
        if args.benchmark:
            print("Nearest rank p95 seconds", {k: round(max(v), 3) for k, v in times.items()})
        print("Checks passed")


if __name__ == "__main__":
    main()
