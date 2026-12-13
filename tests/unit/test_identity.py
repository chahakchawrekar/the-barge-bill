from dataclasses import replace
from datetime import date
from barge.ingest.workbooks import APRow, Inputs
from barge.reconcile.identity import reconcile

a = APRow(
    "1",
    "2028-01",
    "123",
    "45",
    "Vendor",
    "ref",
    date(2028, 1, 2),
    "split",
    10000,
    "1",
    None,
    "A",
    6000,
    None,
    "AP Lines!A3:N3",
)
b = replace(a, line="2", gross=4000, source="AP Lines!A4:N4")


def report(*rows):
    return reconcile(Inputs(ap=rows), [])


def test_split_is_not_duplicate():
    result = report(a, b)
    assert result.ap_cents == result.unknown_cents == 10000
    assert len(result.postings) == 1
    assert not any(p.code == "duplicate_posting" for p in result.problems)


def test_conflicting_headers_do_not_guess():
    result = report(a, replace(b, total=9999))
    assert result.unresolved == 1
    assert result.entries[0].amount is None
    assert "header_conflict" in {p.code for p in result.problems}


def test_allocations_as_explicit_estimate():
    result = report(replace(a, total=None), replace(b, total=None))
    assert result.unknown_cents == 10000
    assert "estimated_total" in {p.code for p in result.problems}


def test_duplicate_line_is_not_an_extra_invoice():
    result = report(a, a, b)
    assert result.unknown_cents == 10000
    assert "allocation_error" in {p.code for p in result.problems}


def test_conflicting_postings_and_other_vendor():
    other = replace(a, company="2", total=6000, source="AP Lines!A10:N10")
    assert report(a, b, other).unresolved == 1
    result = report(a, b, replace(other, vendor_name="Another", vendor="9"))
    assert len(result.entries) == 2 and result.unknown_cents == 16000


def test_numeric_import_and_nulls():
    import pytest
    from barge.ingest.workbooks import cents, optional

    assert optional(" null ") is None and optional(" ") is None
    assert optional("001.009") == "001.009"
    assert cents(-1.25) == -125
    for invalid in ("12.345", "NaN", "=1+2", None):
        with pytest.raises(ValueError):
            cents(invalid)


def test_notice_csv_preserves_empty_sent_date(tmp_path):
    from barge.ingest.workbooks import load_notices

    file = tmp_path / "events.csv"
    file.write_text("Barge,Released at destination,Notice sent,Sent how\nT99,2028-03-12,,\n")
    (notice,) = load_notices(file)
    assert notice.sent is None
    assert notice.source.endswith("row 2")


def test_ap_split_variance():
    result = report(a, replace(b, gross=3999))
    assert result.ap_cents == 10000
    assert "allocation_error" in {p.code for p in result.problems}
