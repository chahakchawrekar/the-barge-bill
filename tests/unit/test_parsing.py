from datetime import date, datetime
from decimal import Decimal
import pytest

from barge.models import Box, Document, Page, Row, Word, FuelLine
from barge.ingest.parse import parse
from barge.ingest.validate import Review

HEADER = ['Pelican River Towing Co', 'Type: Freight', 'Number: NEW-0001',
          'Date: 09/04/2027', 'Contract No.: 12345',
          'Origin: New Port Dest.: Stone Dock']
COLS = ['Barge No. Load Date Unload Date Ref. Code', 'Rate Actual Tons Billed Tons Amount']
FREIGHT = 'Z9b 08/27/2027 09/01/2027 $2.00 56.10 60.00 $120.00'
FUEL = 'Z9b 08/27/2027 Escalator $0.01 56.10 60.00 $0.60'
TOTAL = 'Total: 60.00 $120.60'


def doc(*pages):
    def row(i, text):
        return Row(i, tuple(Word(w, Box(.01, .1, .9, .2)) for w in text.split()))
    return Document('random.pdf', 'c'*64, b'', tuple(
        Page(n, 'Native', tuple(row(i, s) for i, s in enumerate(lines, 1)))
        for n, lines in enumerate(pages, 1)))


def test_split_columns_and_new_month():
    invoice = parse(doc(HEADER + COLS + [FREIGHT, FUEL, TOTAL]))
    assert invoice.invoice_date == date(2027, 9, 4)
    a, b = invoice.lines
    assert a.actual_tons == Decimal('56.10') and a.billed_tons == 60
    assert a.barge == 'Z9b' and b.billed_cents == 60
    assert isinstance(b, FuelLine) and b.freight_id == a.id
    assert a.id != b.id
    assert a.source.row == 9
    assert invoice.total_cents == 12060


def test_repeated_header_across_pages():
    first = HEADER + COLS + [FREIGHT, 'INVOICE Page 1 of 2']
    second = HEADER + COLS + [FUEL, TOTAL, 'INVOICE Page 2 of 2']
    result = parse(doc(first, second))
    assert result.lines[1].source.page == 2
    assert result.lines[1].ordinal == 2
    with pytest.raises(Review):
        parse(doc(first, [s.replace('NEW-0001', 'OTHER') for s in second]))


@pytest.mark.parametrize('lines', [
    [FREIGHT, FUEL, 'Total: 60.00 $120.61'],
    [FREIGHT, FUEL.replace('Z9b', 'X9'), TOTAL],
    [FREIGHT, FUEL.replace('56.10', '56.1O'), TOTAL],
    [FREIGHT, FUEL, 'BROKEN $0.00', TOTAL],
    [FREIGHT, FUEL, TOTAL, 'Z10 123 $0.00'],
    [FREIGHT, 'Total: $120.00'],
    [FREIGHT, FUEL.replace('08/27', '13/27'), TOTAL],
    [FREIGHT, FUEL.replace('$0.60', '$0.600'), TOTAL],
    [FREIGHT, FUEL, FREIGHT, FUEL, 'Total: $241.20'],
])
def test_no_partial_success(lines):
    with pytest.raises(Review) as failure:
        parse(doc(HEADER + COLS + lines))
    assert failure.value.source.page == 1


def test_new_year_zero_and_vendor_misprint():
    rows = ['Pelican River Towing Co','Type: All Purpose Demurrage','Number: ANY-2',
            'Date: 01/05/28','Contract No.: 98765','Dest: Other Dock',
            'Barge Origin Orig PLCE Orig RLSE Dest PLCE Dest RLSE Orig Dest Total Free Net Rate Amount',
            'Days Days Days Days Days',
            'XZ1 Port A 12/23 16:00 12/24 16:00 01/01 07:00 01/02 16:00 1 2 3 8 0 $300.00 $0.00',
            'Total: $0.00']
    line = parse(doc(rows)).lines[0]
    assert line.origin_placed == datetime(2027, 12, 23, 16)
    assert line.destination_released == datetime(2028, 1, 2, 16)
    assert line.billed_cents == 0


def test_positive_credit_and_missing_reference():
    header = [HEADER[0], 'Type: Credit Memo', *HEADER[2:5]]
    for body in [['Reference invoice: ANY-2', 'Credit amount: $10.00'],
                 ['Credit amount: -$10.00']]:
        with pytest.raises(Review):
            parse(doc(header + body))
    row = parse(doc(header + ['Reference invoice: ANY-2', 'Credit amount: ($10.00)'])).lines[0]
    assert row.billed_cents == -1000 and row.reference == 'ANY-2'


def test_swapped_ton_columns():
    cols = COLS[1].replace('Actual Tons Billed Tons', 'Billed Tons Actual Tons')
    invoice = parse(doc(HEADER + [COLS[0], cols, FREIGHT, FUEL, 'Total: 56.10 $120.60']))
    assert invoice.lines[0].actual_tons == 60
    assert invoice.lines[0].billed_tons == Decimal('56.10')


def test_incomplete_document():
    with pytest.raises(Review):
        parse(doc(HEADER + COLS + [FREIGHT, FUEL, TOTAL, 'INVOICE Page 1 of 2']))


def test_missing_or_extra_header():
    for head in [HEADER[1:], HEADER + ['Number: BAD REF'], HEADER + ['Date: 99/30/25']]:
        with pytest.raises(Review):
            parse(doc(head + COLS + [FREIGHT, FUEL, TOTAL]))


def test_review_on_ocr_disagreement(monkeypatch):
    from dataclasses import replace
    from barge.ingest import parse as parser
    d = doc(HEADER + COLS + [FREIGHT, FUEL, TOTAL])
    page = d.pages[0]
    rows = tuple(replace(r, words=tuple(replace(w, confidence=99) for w in r.words)) for r in page.rows)
    scanned = replace(d, pages=(replace(page, method='OCR', rows=rows),))
    monkeypatch.setattr(parser, 'render', lambda *args, **kwargs: None)
    monkeypatch.setattr(parser.ocr, 'read', lambda im: rows[:-1])
    with pytest.raises(Review, match='disagrees') as failure:
        parse(scanned)
    assert failure.value.source.text == TOTAL
    lowered = replace(rows[-1], words=(replace(rows[-1].words[0],confidence=80),))
    with pytest.raises(Review, match='Low confidence'):
        parse(replace(scanned, pages=(replace(scanned.pages[0],rows=rows[:-1]+(
            replace(rows[-1], words=lowered.words + rows[-1].words[1:]),)),)))


def test_table_arithmetic_is_not_rewritten():
    lines = [FREIGHT.replace('$120.00','$121.00'), FUEL, 'Total: $121.60']
    invoice = parse(doc(HEADER + COLS + lines))
    assert invoice.lines[0].billed_cents == 12100
    assert invoice.lines[0].rate == Decimal('2.00')


def test_storage_invalid_dates_and_missing_columns():
    head = [HEADER[0], 'Type: Storage', *HEADER[2:5], 'Storage at New Port fleet, waiting for dock',
            'Barge Fleet In Fleet Out Days Rate Amount']
    for line in ['AB1 08/04/2027 07:00 08/02/2027 07:00 2 $40.00 $80.00',
                 'AB1 08/04/2027 07:00 08/06/2027 07:00 $40.00 $80.00']:
        with pytest.raises(Review):
            parse(doc(head + [line, 'Total: $80.00']))
