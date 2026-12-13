"""Private loopback only. Deliberately reverse the order of the clean rebuild."""
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
import os

root = Path(os.environ["BARGE_SOURCE_DIR"])
with sync_playwright() as api:
    browser = api.chromium.launch(channel="chrome")
    page = browser.new_page()
    page.goto("http://127.0.0.1:8570")
    try:
        page.locator("input[type=file]").set_input_files(
            [str(p) for p in sorted((root / "invoices").glob("*.pdf"), reverse=True)]
        )
        expect(page.get_by_text("Verified browser baseline", exact=True)).to_be_visible(
            timeout=60000
        )
        print("Browser upload verified")
    finally:
        Path("private/M11/upload.txt").write_text(page.locator("body").inner_text())
        browser.close()
