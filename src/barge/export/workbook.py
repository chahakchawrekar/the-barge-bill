"""Excel contract for the assessment. No pricing or settlement rules live here."""
from collections import Counter
from copy import copy
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from textwrap import wrap

from openpyxl import load_workbook
from openpyxl.styles import Alignment
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from barge.reconcile.identity import SABINE, ASCENSION, TENSAS
from barge.rules.cap import LIMIT, NOTICE_DAYS
from barge.rules.vendor import PriceCheck

HEADERS = {
    "Invoice lines": ("Invoice", "Line", "Barge", "Billed ($)", "Decision", "Owed ($)", "Reason"),
    "Client billing": ("Job", "Month", "Idle time ($)", "Fuel ($)", "Total ($)", "Reason"),
    "Problems": ("Invoice", "Problem", "What the accounts team should do"),
}
JOBS = (f"{SABINE} Sabine Pass", f"{ASCENSION} Ascension", f"{TENSAS} Tensas")
MONTHS = ("2026-06", "2026-07", "2026-08")
KEYS = [(j, m) for j in JOBS for m in MONTHS]


def _template(data):
    try:
        w = load_workbook(BytesIO(data))
    except Exception as exc:
        raise ValueError("Cannot open the results template.") from exc
    if w.sheetnames != list(HEADERS) or w._external_links or w.defined_names:
        raise ValueError("Unexpected template sheets or links.")
    for sheet in w:
        expected = [HEADERS[sheet.title]]
        if sheet.title == "Client billing":
            expected.extend((j, m, None, None, None, None) for j, m in KEYS)
        if (
            list(sheet.values) != expected
            or sheet.sheet_state != "visible"
            or sheet.merged_cells.ranges
            or any(c.hyperlink for row in sheet for c in row)
        ):
            raise ValueError(
                "Check template headers, job and month keys, and blank output cells."
            )
    return w


def dollars(cents):
    return Decimal(cents) / 100


def _reason(r):
    check = r.check
    if r.duplicate_of:
        calc = r.reason
    elif isinstance(check, PriceCheck):
        calc = f"Contract 1.{check.rule[1:]}. Printed rate {check.printed_rate:.2f}. {check.calculation}"
    else:
        clock = check.clock
        rule = "1.3" if r.line.kind == "demurrage" else "1.4"
        rates = Counter(u.cents for u in clock.units if u.cents)
        formula = (
            " + ".join(f"{count} × {dollars(rate):.2f}" for rate, count in rates.items())
            or "0 paid days"
        )
        holidays = [u.start.date().isoformat() for u in clock.units if u.holiday and u.before]
        calc = f"Contract {rule}. {clock.days} days, {clock.paid} paid. {formula} = {dollars(r.expected):,.2f}."
        if holidays:
            calc += " Free time paused on " + ", ".join(holidays) + "."
        calc += " Check " + ", ".join(check.flags) + "."
    if r.correction:
        calc += f" Credit applied {dollars(r.correction):,.2f}."
    return f"Page {r.source.page}, {r.line.kind}. {calc} Open dispute {dollars(r.open):,.2f}."


def _client(ledger, m):
    if m.job != ASCENSION:
        return " ".join(m.reasons)
    notices = Counter(
        x.notice.status
        for x in ledger.clients.lines
        if x.job == m.job and x.month == m.month and x.notice
    )
    detail = (
        ", ".join(f"{n} {k.lower()}" for k, n in sorted(notices.items())) or "no idle releases"
    )
    return f"{NOTICE_DAYS}-day notice window, {detail}. " f"{m.used:,.2f} of {m.tons:,.2f} tons within the {LIMIT:,} ton cap. " + m.reasons[
        0
    ] + "." + (
        f" Includes provisional storage of {dollars(m.held):,.2f} on hold for terminal evidence."
        if m.held
        else ""
    )


def _rows(ledger, preview):
    if ledger.coverage.partial or ledger.coverage.empty:
        raise ValueError("Complete the review before exporting.")
    months = {(m.job, m.month): m for m in ledger.clients.months}
    scope = {month for _, month in KEYS}
    lines = []
    for r in sorted(ledger.vendor.rows, key=lambda r: (r.issued, r.number, r.line.ordinal)):
        if r.open and r.month in scope:
            lines.append(
                (
                    r.number,
                    r.line.ordinal,
                    r.line.barge,
                    dollars(r.face),
                    "Dispute",
                    dollars(r.expected),
                    _reason(r),
                )
            )
    billing = []
    for job, period in KEYS:
        m = months.get((job.split()[0], period))
        amounts = (m.idle, m.fuel, m.total) if m else (0, 0, 0)
        reason = _client(ledger, m) if m else "No invoice activity for this period."
        billing.append(
            (job, period, *map(dollars, amounts), ("Preview only. " if preview else "") + reason)
        )
    problems = list(
        dict.fromkeys(
            (p.number, p.code.replace("_", " ").capitalize() + ". " + p.detail, p.action)
            for p in ledger.problems
        )
    )
    return lines, billing, problems


def _literal(value):
    if not isinstance(value, str):
        return value
    text = ILLEGAL_CHARACTERS_RE.sub(" ", value)
    if not text.strip() or len(text) > 32767:
        raise ValueError("Invalid workbook text.")
    return text


def build(ledger, template, *, preview=False):
    w = _template(template)
    tables = _rows(ledger, preview)
    expected = []
    for sheet, rows in zip(w, tables):
        if sheet.title == "Problems":
            sheet.column_dimensions["A"].width = 29
        values = [HEADERS[sheet.title]]
        expected.append(values)
        for i, row in enumerate(rows, 2):
            row = tuple(map(_literal, row))
            values.append(row)
            height = 1
            for j, value in enumerate(row, 1):
                cell = sheet.cell(i, j)
                align = copy(cell.alignment)
                align.vertical = "center"
                cell.alignment = align
                if sheet.title == "Client billing" and j <= 2:
                    continue
                cell.value = value
                if isinstance(value, str):
                    cell.data_type = "s"
                    width = sheet.column_dimensions[cell.column_letter].width
                    height = max(height, len(wrap(value, max(5, int(width * 0.84)))))
                    cell.alignment = Alignment(vertical="center", wrap_text=True)
                elif isinstance(value, Decimal):
                    cell.number_format = "0.00"
            sheet.row_dimensions[i].height = min(405, 18 * height + 5)
    out = BytesIO()
    w.save(out)
    data = out.getvalue()
    saved = load_workbook(BytesIO(data))
    if saved.sheetnames != list(HEADERS):
        raise ValueError("Workbook sheet mismatch.")
    for sheet, table in zip(saved, expected, strict=True):
        for row, values in zip(sheet.rows, table, strict=True):
            for cell, value in zip(row, values, strict=True):
                if isinstance(value, Decimal):
                    ok = (
                        cell.data_type == "n"
                        and cell.number_format == "0.00"
                        and Decimal(str(cell.value)) == value
                    )
                else:
                    ok = cell.value == value and cell.data_type == (
                        "s" if isinstance(value, str) else "n"
                    )
                if not ok:
                    raise ValueError(f"Workbook mismatch at {sheet.title} {cell.coordinate}.")
    return data


def export(session):
    if session.blocked or session.ledger.coverage.empty:
        raise ValueError("Complete the review before exporting.")
    if not session.base or not session.base.template:
        raise ValueError("The results template is unavailable.")
    template = session.base.template
    preview = session.mode != "baseline" or session.dirty
    key = (session.ledger.revision, sha256(template).digest(), preview)
    if session.download is None or session.download[0] != key:
        session.download = (key, build(session.ledger, template, preview=preview))
    return session.download[1]
