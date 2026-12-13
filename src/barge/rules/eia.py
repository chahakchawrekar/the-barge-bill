"""Public, monthly EIA observations. One IndexBook per session, no invoice inputs."""
import base64
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone, date
from decimal import Decimal
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re
import time
from types import MappingProxyType
from typing import Mapping

import requests

SERIES = "EMD_EPD2D_PTE_R30_DPG"
URL = f"https://www.eia.gov/dnav/pet/hist/LeafHandler.ashx?n=PET&s={SERIES}&f=M"
TITLE = "Gulf Coast No 2 Diesel Retail Prices (Dollars per Gallon)"
HEADERS = "Year Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
PARSER = "eia-monthly-v1"


@dataclass(frozen=True)
class Index:
    month: str
    value: Decimal
    snapshot_id: str
    release: date
    retrieved: datetime
    url: str = URL


@dataclass(frozen=True)
class Missing:
    month: str
    reason: str


def _section(html, name):
    parts = re.findall(rf"<{name}\b[^>]*>(.*?)</{name}>", html, re.I | re.S)
    if len(parts) != 1:
        raise ValueError(f"Expected one EIA {name}")
    return parts[0]


@dataclass(frozen=True)
class Snapshot:
    raw: bytes = field(repr=False)
    retrieved: datetime
    release: date
    values: Mapping[str, str]

    @classmethod
    def parse(cls, raw, retrieved):
        if retrieved.tzinfo is None:
            raise ValueError("Missing retrieval timezone")
        retrieved = retrieved.astimezone(timezone.utc)
        html = unescape(raw.decode("latin-1"))
        if " ".join(_section(html, "title").split()) != TITLE or f"/{SERIES}m.xls" not in html:
            raise ValueError("Unexpected EIA series, units or frequency")
        headings = re.findall(r"<th\b[^>]*>(.*?)</th>", _section(html, "thead"), re.I | re.S)
        if [h.strip() for h in headings] != HEADERS:
            raise ValueError("Unexpected EIA month sequence")
        matches = re.findall(r">\s*Release Date:\s*([0-9/]+)\s*<", html, re.I)
        if len(matches) != 1:
            raise ValueError("Missing EIA release date")
        release = datetime.strptime(matches[0], "%m/%d/%Y").date()
        if release > retrieved.date():
            raise ValueError("EIA release is in the future")
        prices = {}
        years = set()
        body = _section(html, "tbody")
        for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", body, re.S | re.I):
            cells = [x.strip() for x in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S | re.I)]
            if cells == [""]:
                continue
            if len(cells) != 13 or not re.fullmatch(r"[0-9]{4}", cells[0]) or cells[0] in years:
                raise ValueError("Invalid or repeated EIA year row")
            years.add(cells[0])
            for number, value in enumerate(cells[1:], 1):
                month = f"{cells[0]}-{number:02d}"
                if value in ("", "NA", "W", "-", "--"):
                    continue
                if not re.fullmatch(r"[0-9]+\.[0-9]{3}", value) or Decimal(value) <= 0:
                    raise ValueError("Invalid EIA price")
                if month < release.strftime("%Y-%m"):
                    prices[month] = value
        if not prices:
            raise ValueError("No completed months in EIA table")
        return cls(raw, retrieved, release, MappingProxyType(prices))

    def bundle(self):
        data = dict(
            url=URL,
            series=SERIES,
            frequency="M",
            unit="USD/gallon",
            parser=PARSER,
            retrieved=self.retrieved.isoformat(),
            release=self.release.isoformat(),
            raw_sha256=sha256(self.raw).hexdigest(),
            raw_base64=base64.b64encode(self.raw).decode(),
            values=dict(self.values),
        )
        return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()

    @property
    def id(self):
        return sha256(self.bundle()).hexdigest()

    def diff(self, previous):
        return {
            m: (previous.values.get(m), self.values.get(m))
            for m in sorted(self.values.keys() | previous.values.keys())
            if previous.values.get(m) != self.values.get(m)
        }

    def save(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (self.id + ".json")
        try:
            with path.open("xb") as file:
                file.write(self.bundle())
        except FileExistsError:
            Snapshot.load(folder, self.id)
        return self.id

    @classmethod
    def load(cls, folder, pin):
        if not re.fullmatch("[a-f0-9]{64}", pin):
            raise ValueError("Invalid EIA snapshot identifier")
        data = (folder / (pin + ".json")).read_bytes()
        return cls.from_bytes(data, pin)

    @classmethod
    def from_bytes(cls, data, pin):
        if sha256(data).hexdigest() != pin:
            raise ValueError("EIA snapshot checksum failed")
        obj = json.loads(data)
        result = cls.parse(
            base64.b64decode(obj["raw_base64"], validate=True),
            datetime.fromisoformat(obj["retrieved"]),
        )
        if result.bundle() != data:
            raise ValueError("Snapshot does not reproduce from the raw EIA response")
        return result


def load_pin(folder: Path):
    return Snapshot.load(folder, (folder / "pinned.txt").read_text().strip())


def fetch():
    for attempt in range(3):
        try:
            with requests.get(URL, timeout=(3, min(10,max(1,int(os.getenv('EIA_TIMEOUT_SECONDS','6'))))), allow_redirects=False, stream=True) as response:
                if response.status_code == 429 or 500 <= response.status_code < 600:
                    raise requests.ConnectionError("Temporary EIA error")
                if response.status_code != 200:
                    raise ValueError("EIA request refused or redirected")
                raw = bytearray()
                for block in response.iter_content(16384):
                    raw.extend(block)
                    if len(raw) > 2_000_000:
                        raise ValueError("Oversize EIA response")
                return Snapshot.parse(bytes(raw), datetime.now(timezone.utc))
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 2:
                raise
            time.sleep(0.3 * (2**attempt))


class IndexBook:
    """Oldest observed value wins until a new run is explicitly started."""

    def __init__(self, baseline: Snapshot | None, loader=fetch):
        self.snapshots = [baseline] if baseline else []
        self.pinned_count = len(self.snapshots)
        self.loader = loader
        self.attempted = False
        self.error = None

    def session_bundle(self) -> bytes | None:
        """Include the baseline for replay whenever a session adds an observation."""
        if len(self.snapshots) == self.pinned_count:
            return None
        return b"[" + b",".join(s.bundle() for s in self.snapshots) + b"]"

    def retry(self):
        self.attempted = False
        self.error = None

    def get_eia_monthly_index(self, month: str) -> Index | Missing:
        if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month):
            raise ValueError("Expected YYYY-MM")
        for snap in self.snapshots:
            if month in snap.values:
                return Index(
                    month, Decimal(snap.values[month]), snap.id, snap.release, snap.retrieved
                )
        if not self.attempted:
            self.attempted = True
            try:
                new = self.loader()
                if all(s.id != new.id for s in self.snapshots):
                    self.snapshots.append(new)
            except (ValueError, OSError):
                self.error = "Official EIA data unavailable or failed verification"
            return self.get_eia_monthly_index(month)
        return Missing(month, self.error or "No completed monthly observation published")


if __name__ == "__main__":
    folder = Path("private/snapshots")
    snapshot = fetch()
    pin = snapshot.save(folder)
    # First capture only. Revisions are retained separately for deliberate comparison.
    if not (folder / "pinned.txt").exists():
        with (folder / "pinned.txt").open("x") as f:
            f.write(pin + "\n")
    else:
        print("Changes from pinned version", snapshot.diff(load_pin(folder)))
    print(pin, snapshot.retrieved, snapshot.release, len(snapshot.values))
