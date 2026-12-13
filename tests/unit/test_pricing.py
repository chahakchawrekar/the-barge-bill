from datetime import datetime, timezone
from decimal import Decimal as D
import pytest

from barge.policy import POLICY
from barge.rules.vendor import fuel_rate, freight_tons, extension, assess
from barge.rules.eia import Snapshot, IndexBook, Missing, SERIES, URL, fetch

STAMP = datetime(2030, 4, 9, tzinfo=timezone.utc)


def table(value="4.606", extra=""):
    headers = "Year Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    values = ["2030", "2.500", "NA", value, "9.999"] + [""] * 8
    return (
        "<title>Gulf Coast No 2 Diesel Retail Prices (Dollars per Gallon)</title>"
        f'<a href="../hist_xls/{SERIES}m.xls">data</a><thead><tr>'
        + "".join(f"<th>{x}</th>" for x in headers)
        + "</tr></thead><tbody><tr>"
        + "".join(f"<td>{x}</td>" for x in values)
        + "</tr>"
        + extra
        + "</tbody><td>Release Date: 4/8/2030</td>"
    ).encode()


@pytest.mark.parametrize(
    "origin,dock,contract,rate,minimum",
    [
        ("Riverbend Quarry", "Gulf Terminal Dock", "51207", "18.40", 2760000),
        ("Ohio Valley Stone", "Gulf Terminal Dock", "51207", "19.85", 2977500),
        ("Riverbend Qry", "River Road Dock", "51219", "16.65", 2497500),
        ("Riverbend Quarry", "Tensas Landing", "51233", "12.90", 1935000),
    ],
)
def test_routes(origin, dock, contract, rate, minimum):
    route = POLICY.route(origin, dock, contract)
    assert route.rate == D(rate)
    for actual in ["1", "1499.99", "1500"]:
        assert extension(freight_tons(D(actual)), route.rate) == minimum
    assert freight_tons(D("1500.01")) == D("1500.01")
    assert extension(freight_tons(D("1500.01")), route.rate) == minimum + round(D(rate))


def test_route_conflicts():
    for origin, dock, contract in [
        ("Paducah, KY - Riverbend Quarry", "Gulf Terminal Dock", "51207"),
        ("Unknown", "Tensas Landing", "51233"),
        ("Ohio Valley Stone", "River Road Dock", "51219"),
        ("Ohio Valley Stone", "Gulf Terminal Dock", "51233"),
    ]:
        assert POLICY.route(origin, dock, contract) is None
    with pytest.raises(ValueError):
        freight_tons(D(0))


@pytest.mark.parametrize(
    "index,expected", [("2.49", "0"), ("2.50", "0"), ("2.52", "0.04"), ("4.606", "3.69")]
)
def test_floor_and_rate_rounding(index, expected):
    assert fuel_rate(D(index), D("1.75")) == D(expected)
    assert fuel_rate(D("4.606"), D("1.40")) == D("2.95")
    assert extension(D("1500.50"), D("1.01")) == 151551


def test_pinning_and_revision(tmp_path):
    snap = Snapshot.parse(table(), STAMP)
    pin = snap.save(tmp_path)
    assert Snapshot.load(tmp_path, pin) == snap
    new = Snapshot.parse(table("5.500"), STAMP)
    assert new.diff(snap)["2030-03"] == ("4.606", "5.500")
    book = IndexBook(snap, lambda: new)
    assert isinstance(book.get_eia_monthly_index("2030-02"), Missing)
    assert book.get_eia_monthly_index("2030-03").value == D("4.606")
    assert isinstance(book.get_eia_monthly_index("2030-04"), Missing)
    assert book.get_eia_monthly_index("2030-03").url == URL
    path = tmp_path / (pin + ".json")
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError):
        Snapshot.load(tmp_path, pin)


@pytest.mark.parametrize(
    "old,new",
    [
        (b"Gulf Coast", b"US"),
        (b"Gallon", b"Liter"),
        (b"Feb", b"Mar"),
        (b"4.606", b"-1"),
        (b"4.606", b"Infinity"),
        (b"4.606", b"0.000"),
        (b"m.xls", b"w.xls"),
    ],
)
def test_bad_source(old, new):
    with pytest.raises(ValueError):
        Snapshot.parse(table().replace(old, new), STAMP)


def test_duplicate_year_and_missing_values():
    raw = table()
    with pytest.raises(ValueError):
        Snapshot.parse(raw.replace(b"</tbody>", raw.split(b"<tbody>")[1]), STAMP)
    for text in ("NA", "W", "--", ""):
        assert "2030-03" not in Snapshot.parse(table(text), STAMP).values


def test_outage_and_retry():
    calls = []

    def unavailable():
        calls.append(True)
        raise OSError("offline")

    book = IndexBook(Snapshot.parse(table(), STAMP), unavailable)
    assert isinstance(book.get_eia_monthly_index("2028-02"), Missing)
    assert isinstance(book.get_eia_monthly_index("2028-03"), Missing)
    assert len(calls) == 1
    assert book.get_eia_monthly_index("2030-03").value == D("4.606")
    book.retry()
    assert isinstance(book.get_eia_monthly_index("2028-02"), Missing)
    assert len(calls) == 2


def test_fetch_retries_only_transient(monkeypatch):
    from barge.rules import eia
    import requests

    attempts = []

    def fail(url, **kwargs):
        assert url == URL and not kwargs["allow_redirects"]
        attempts.append(url)
        raise requests.Timeout()

    monkeypatch.setattr(eia.requests, "get", fail)
    monkeypatch.setattr(eia.time, "sleep", lambda delay: None)
    with pytest.raises(requests.Timeout):
        fetch()
    assert len(attempts) == 3


def test_overlay_retains_original_values():
    baseline = Snapshot.parse(table(), STAMP)
    overlay = Snapshot.parse(table("5.000").replace(b">NA<", b">4.125<"), STAMP)
    book = IndexBook(baseline, lambda: overlay)
    assert book.get_eia_monthly_index("2030-02").snapshot_id == overlay.id
    assert book.get_eia_monthly_index("2030-03").snapshot_id == baseline.id
    assert book.get_eia_monthly_index("2030-03").value == D("4.606")
    with pytest.raises(ValueError):
        book.get_eia_monthly_index("2030-13")


def test_export_first_live_snapshot_without_pin():
    import json

    live = Snapshot.parse(table(), STAMP)
    book = IndexBook(None, lambda: live)
    assert book.session_bundle() is None
    book.get_eia_monthly_index("2030-03")
    assert json.loads(book.session_bundle()) == [json.loads(live.bundle())]
    pinned = IndexBook(live, lambda: Snapshot.parse(table("5.500"), STAMP))
    assert pinned.session_bundle() is None
    pinned.get_eia_monthly_index("2030-02")
    assert len(json.loads(pinned.session_bundle())) == 2
