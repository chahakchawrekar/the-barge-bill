"""Read trusted local accounting sources. Keep cell addresses with every record."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import csv
from pathlib import Path
from openpyxl import load_workbook


@dataclass(frozen=True)
class APRow:
    company: str
    period: str
    transaction: str
    vendor: str
    vendor_name: str
    number: str
    issued: date
    description: str
    total: int | None
    line: str
    job: str | None
    phase: str
    gross: int
    attachment: str | None
    source: str


@dataclass(frozen=True)
class Mapping:
    key: str
    attachment: str
    filename: str
    source: str


@dataclass(frozen=True)
class TrackerRow:
    issued: date
    number: str
    category: str
    amount: int
    detail: str
    notes: str
    source: str


@dataclass(frozen=True)
class Notice:
    barge: str
    released: date
    sent: date | None
    channel: str
    source: str


@dataclass(frozen=True)
class Inputs:
    ap: tuple[APRow, ...] = ()
    mappings: tuple[Mapping, ...] = ()
    tracker: tuple[TrackerRow, ...] = ()
    notices: tuple[Notice, ...] = ()
    # month key, idle, fuel, total, evidence
    summaries: tuple[tuple[str, int, int, int, str], ...] = ()


def optional(value):
    text = "" if value is None else str(value).strip()
    return None if text.upper() in ("NULL", "") else text


def required(value):
    text = optional(value)
    if text is None:
        raise ValueError("Required value is missing")
    return text


def day(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(required(value))


def cents(value):
    try:
        x = Decimal(required(value))
        if not x.is_finite() or abs(x) >= 10**15 or x * 100 != (x * 100).to_integral_value():
            raise ValueError("Expected an exact amount in cents")
        return int(x * 100)
    except InvalidOperation as exc:
        raise ValueError("Invalid monetary cell") from exc


def sheet_rows(sheet, header_index, labels):
    rows = sheet.iter_rows(min_row=header_index, values_only=True)
    if tuple(next(rows, ())) != tuple(labels.split("|")):
        raise ValueError(f"Unexpected columns in {sheet.title} row {header_index}")
    for i, cells in enumerate(rows, header_index + 1):
        if any(v is not None for v in cells):
            yield i, cells


def load_ap(path):
    book = load_workbook(path, read_only=True, data_only=False)
    rows, maps = [], []
    source = path.name
    try:
        header = "APCo|Mth|APTrans|Vendor|VendorName|APRef|InvDate|Description|InvTotal|APLine|Job|Phase|GrossAmt|UniqueAttchID"
        for n, cells in sheet_rows(book["AP Lines"], 2, header):
            source = f"AP Lines!A{n}:N{n}"
            (
                co,
                month,
                trans,
                vendor,
                name,
                ref,
                issued,
                desc,
                total,
                line,
                job,
                phase,
                gross,
                key,
            ) = cells
            rows.append(
                APRow(
                    required(co),
                    day(month).isoformat()[:7],
                    required(trans),
                    required(vendor),
                    required(name),
                    required(ref),
                    day(issued),
                    optional(desc) or "",
                    cents(total) if optional(total) else None,
                    required(line),
                    optional(job),
                    optional(phase) or "",
                    cents(gross),
                    optional(key),
                    source,
                )
            )
        for n, cells in sheet_rows(
            book["Attachment Map"], 1, "UniqueAttchID|AttachmentID|FileName"
        ):
            source = f"Attachment Map!A{n}:C{n}"
            maps.append(Mapping(*(required(v) for v in cells), source))
        if not rows:
            raise ValueError("Empty AP export")
        return tuple(rows), tuple(maps)
    except (KeyError, ValueError) as exc:
        raise ValueError(f"{source} · {exc}") from exc
    finally:
        book.close()


def load_tracker(path):
    book = load_workbook(path, read_only=True, data_only=False)
    entries, summaries, seen = [], [], set()
    source = path.name
    try:
        for n, cells in sheet_rows(book["Summary"], 2, "Month|Demurrage|Fuel Surcharge|Total"):
            source = f"Summary!A{n}:D{n}"
            name = required(cells[0])
            sheet = book[name]
            seen.add(name)
            month = datetime.strptime(" ".join(sheet["A1"].value.split()[:2]), "%b %Y").strftime(
                "%Y-%m"
            )
            summaries.append((month, *(cents(v) for v in cells[1:]), source))
            category = None
            for i, row in enumerate(sheet.values, 1):
                source = f"{name}!A{i}:E{i}"
                if not row[0] or i == 1:
                    continue
                if row[0] == "Invoice Date":
                    if row[1] != "Invoice Number":
                        raise ValueError("Invalid tracker columns")
                    category = {"Invoice Amount": "demurrage", "Fuel Surcharge Total": "fuel"}[
                        row[2]
                    ]
                elif row[0] in (
                    "DEMURRAGE CHARGES",
                    "FUEL SURCHARGE CHARGES",
                    "DEMURRAGE SUBTOTAL",
                    "FUEL SURCHARGE SUBTOTAL",
                    "MONTH TOTAL",
                ):
                    category = None
                elif category:
                    entries.append(
                        TrackerRow(
                            day(row[0]),
                            required(row[1]),
                            category,
                            cents(row[2]),
                            optional(row[3]) or "",
                            optional(row[4]) or "",
                            source,
                        )
                    )
                else:
                    raise ValueError("Unrecognized tracker section")
        if (
            not summaries
            or seen != set(book.sheetnames) - {"Summary"}
            or len(seen) != len(summaries)
        ):
            raise ValueError("Tracker month index incomplete or repeated")
        return tuple(entries), tuple(summaries)
    except (ValueError, KeyError, AttributeError) as exc:
        raise ValueError(f"{source} · {exc}") from exc
    finally:
        book.close()


def load_notices(path):
    notices = []
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = csv.reader(file, strict=True)
        if next(rows, None) != ["Barge", "Released at destination", "Notice sent", "Sent how"]:
            raise ValueError("Invalid notice header")
        for n, fields in enumerate(rows, 2):
            if not fields:
                continue
            source = f"{path.name} row {n}"
            try:
                barge, release, sent, channel = fields
                notices.append(
                    Notice(
                        required(barge),
                        day(release),
                        day(sent) if optional(sent) else None,
                        optional(channel) or "",
                        source,
                    )
                )
            except ValueError as exc:
                raise ValueError(f"{source} · {exc}") from exc
    return tuple(notices)


def load_inputs(root: Path) -> Inputs:
    ap, mappings = load_ap(root / "ap_export.xlsx")
    tracker, summaries = load_tracker(root / "pm_tracker_sabine.xlsx")
    return Inputs(ap, mappings, tracker, load_notices(root / "notices_ascension.csv"), summaries)
