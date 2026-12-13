"""Normalize Pelican documents. A failed document never contributes partial rows."""
from hashlib import sha256
import re

from barge.ingest import ocr
from barge.ingest.pages import render
from barge.ingest.validate import Review, calendar_date, cents, decimal, events, validate_lines
from barge.models import (CreditMemo, DemurrageLine, Document, FreightLine, FuelLine,
                          Invoice, SourceReference, StorageLine)

TYPES = {'freight': 'freight', 'all purpose demurrage': 'demurrage',
         'demurrage': 'demurrage', 'storage': 'storage', 'credit memo': 'credit'}
HEADINGS = {
    'freight': r'barge(?: no)? load date unload date(?: ref code)? rate (actual tons billed tons|billed tons actual tons) amount',
    'storage': r'barge fleet in fleet out days rate amount',
    'demurrage': r'barge origin orig plce orig rlse dest plce dest rlse orig dest total free net rate amount(?: days){0,5}',
}
IDENTIFIER = r'[A-Za-z0-9][A-Za-z0-9._/-]*'


def _digest(*parts):
    return sha256('\0'.join(map(str, parts)).encode()).hexdigest()


def _references(doc):
    return [SourceReference(digest=doc.digest, page=p.number, row=r.ordinal, text=r.text,
                            method=p.method, box=r.box, turns=p.turns, words=r.words)
            for p in doc.pages for r in p.rows]


def _header(refs):
    evidence, fields = [], {}
    patterns = {
        'number': rf'\b(?:invoice )?number\s*:\s*({IDENTIFIER})$',
        'invoice_date': r'\bdate\s*:\s*(\S+)$',
        'contract': r'\bcontract\s*(?:no\.?|number|#)\s*:\s*(\d+)$',
        'kind': r'^type\s*:\s*(.+)$',
        'vendor': r'^(Pelican River Towing Co)\b',
        'origin': r'^origin:\s*(.+?)(?=\s+dest\.?\s*:|$)',
        'destination': r'(?:\bdest\.?\s*:\s*|^storage at )(.+?)(?: fleet,.*)?$',
        'reference': rf'^reference invoice:\s*({IDENTIFIER})$',
        'barge': rf'^barge ({IDENTIFIER}):',
        'released': r'\btrip released (\S+)',
        'stated_amount': r'^invoice amount\s*:?\s*(\S+)$',
    }
    labels = {
        'number': r'\bnumber\s*:',
        'contract': r'\bcontract\s*(?:no\.?|number|#)\s*:',
        'invoice_date': r'\bdate\s*:',
    }
    for ref in refs:
        for name, label in labels.items():
            if name == 'number' and re.search(labels['contract'], ref.text, re.I):
                continue
            if re.search(label, ref.text, re.I) and not re.search(patterns[name], ref.text, re.I):
                raise Review(f'Malformed {name}', ref)
        for key, pattern in patterns.items():
            if key == 'number' and re.search(labels['contract'], ref.text, re.I):
                continue
            match = re.search(pattern, ref.text, re.I)
            if not match:
                continue
            value = match[1].strip()
            if key in fields and fields[key] != value:
                raise Review(f'Conflicting {key} in document', ref)
            fields[key] = value
            if not evidence or ref != evidence[-1]:
                evidence.append(ref)
    for key in ('vendor', 'number', 'invoice_date', 'kind', 'contract'):
        if key not in fields:
            raise Review(f'Missing or unsupported {key}', refs[0])
    kind = TYPES.get(fields['kind'].casefold())
    if kind is None:
        raise Review('Unsupported invoice type', refs[0])
    fields['kind'] = kind
    for key in {'freight': ('origin','destination'), 'storage': ('destination',),
                'demurrage': ('destination',), 'credit': ('reference',)}[kind]:
        if key not in fields:
            raise Review(f'Missing {key}', refs[0])
    for key in ('invoice_date', 'released'):
        if key in fields:
            ref = next(r for r in evidence if re.search(patterns[key], r.text, re.I))
            try:
                fields[key] = calendar_date(fields[key])
            except ValueError as exc:
                raise Review('Invalid invoice or trip date', ref) from exc
    if 'released' in fields and fields['released'] > fields['invoice_date']:
        raise Review('Trip release after credit memo date', ref)
    return fields, tuple(evidence)


def _table(page, kind):
    # Normalize stacked column headings, retaining actual/billed order.
    start = next((i for i, r in enumerate(page) if re.match(r'^barge\b', r.text, re.I)), None)
    if start is None:
        raise Review('No supported charge table on page', page[0])
    header = ''
    for i in range(start, min(len(page), start+5)):
        header = (header + ' ' + page[i].text.lower().replace('.', '')).strip()
        if re.fullmatch(HEADINGS[kind], header):
            end = i+1
            if kind == 'demurrage' and end < len(page) and re.fullmatch(
                    r'days(?: days){4}', page[end].text, re.I):
                end += 1
            return end, 'billed tons actual tons' in header
    raise Review('Unrecognized column headings or order', page[start])


def _base(ref, invoice_id, ordinal, barge, amount):
    return dict(id=_digest(ref.digest, ref.page, ref.row), invoice_id=invoice_id,
                ordinal=ordinal, barge=barge, billed_cents=cents(amount), source=ref)


def _charge(ref, fields, invoice_id, ordinal, reversed_tons):
    tokens = ref.text.split()
    if len(tokens) < 6 or not re.fullmatch(IDENTIFIER, tokens[0]):
        raise ValueError('Incomplete charge row')
    base = _base(ref, invoice_id, ordinal, tokens[0], tokens[-1])
    issued = fields['invoice_date']
    dest = fields['destination']
    if fields['kind'] == 'freight':
        if len(tokens) not in (6, 7):
            raise ValueError('Invalid freight columns')
        load = calendar_date(tokens[1])
        if load > issued:
            raise ValueError('Load after invoice')
        actual, billed = map(decimal, tokens[-3:-1])
        if reversed_tons:
            actual, billed = billed, actual
        base.update(load=load, origin=fields['origin'], destination=dest,
                    actual_tons=actual, billed_tons=billed, rate=decimal(tokens[-4]))
        if len(tokens) == 7 and tokens[2].casefold() == 'escalator':
            return FuelLine(**base, freight_id='pending')
        unload = calendar_date(tokens[2]) if len(tokens) == 7 else None
        if unload and not load <= unload <= issued:
            raise ValueError('Unload outside trip window')
        return FreightLine(**base, unload=unload)

    base.update(destination=dest, rate=decimal(tokens[-2]))
    if fields['kind'] == 'storage':
        if len(tokens) != 8 or not tokens[-3].isdigit():
            raise ValueError('Invalid storage columns')
        start, end = events(tokens[1:5], issued)
        return StorageLine(**base, fleet_in=start, fleet_out=end, days=int(tokens[-3]))

    if len(tokens) < 17 or not all(t.isdecimal() for t in tokens[-7:-2]):
        raise ValueError('Invalid demurrage columns')
    origin = ' '.join(tokens[1:-15])
    if not origin or any(c in origin for c in '/$:'):
        raise ValueError('Ambiguous origin')
    op, ot, dp, dt = events(tokens[-15:-7], issued)
    a, b, total, free, net = map(int, tokens[-7:-2])
    return DemurrageLine(**base, origin=origin, origin_placed=op, origin_released=ot,
                         destination_placed=dp, destination_released=dt, origin_days=a,
                         destination_days=b, total_days=total, free_days=free, net_days=net)


def _pair(lines):
    groups = {}
    for line in lines:
        if isinstance(line, FreightLine):
            groups.setdefault((line.barge, line.load), []).append(line)
    for i, line in enumerate(lines):
        if isinstance(line, FuelLine):
            matches = groups.get((line.barge, line.load), [])
            if len(matches) != 1:
                raise Review('Escalator has no unique freight match', line.source)
            lines[i] = line.model_copy(update={'freight_id': matches[0].id})


def _check_scan(doc, references):
    for page in doc.pages:
        if page.method != 'OCR':
            continue
        relevant = [r for r in references if r.page == page.number]
        if not relevant:
            continue
        # Different sampling resolution, same local engine. Never vote away a disagreement.
        try:
            second = ocr.read(render(doc.data, page.number, page.turns, dpi=350))
        except ValueError as exc:
            raise Review('Unable to confirm OCR', relevant[0]) from exc
        for ref in relevant:
            if any(w.confidence is None or w.confidence < 90 for w in ref.words):
                raise Review('Low confidence on a required scan field', ref)
            if not any(row.text == ref.text and abs(row.box.y0-ref.box.y0) < .008 for row in second):
                raise Review('Second scan read disagrees', ref)


def parse(doc: Document) -> Invoice:
    refs = _references(doc)
    if not refs:
        raise ValueError('No source evidence')
    fields, evidence = _header(refs)
    kind = fields['kind']
    identity = _digest(fields['vendor'].casefold(), fields['number'].upper())
    lines, totals = [], []
    for page in doc.pages:
        rows = [r for r in refs if r.page == page.number]
        if not rows:
            raise Review('Unreadable page', refs[0])
        start, reverse = (0, False) if kind == 'credit' else _table(rows, kind)
        for ref in rows:
            marker = re.fullmatch(r'(?:invoice )?page (\d+) of (\d+)', ref.text, re.I)
            if marker and (int(marker[1]), int(marker[2])) != (page.number, len(doc.pages)):
                raise Review('Missing, repeated or out-of-order page', ref)
        count = len(lines)
        for i, ref in enumerate(rows):
            text = ref.text
            if re.fullmatch(r'(?:invoice )?page \d+ of \d+', text, re.I):
                continue
            if re.match(r'^(?:credit amount|total)\s*:', text, re.I):
                if ref.page != len(doc.pages):
                    raise Review('Final total before end of document', ref)
                totals.append(ref)
                continue
            if start > i or kind == 'credit':
                if re.search(r'\b\d{1,2}/\d{1,2}(?:/\d+)?\s+\d{1,2}:\d{2}', text):
                    raise Review('Event row outside charge table', ref)
                if re.search(r'\$[\d,]+\.\d{2}\s*$', text) and ref not in evidence:
                    raise Review('Unassigned charge outside table', ref)
                continue
            if totals:
                if re.match(r'^(?:note:|loaded in )', text, re.I) and '$' not in text:
                    continue
                raise Review('Unexpected content after total', ref)
            try:
                lines.append(_charge(ref, fields, identity, len(lines)+1, reverse))
            except ValueError as exc:
                raise Review('Malformed charge, date or numeric field', ref) from exc
        if kind != 'credit' and len(lines) == count:
            raise Review('No charge rows on page', rows[start-1])
    if len(totals) != 1:
        raise Review('Expected one final printed total', totals[-1] if totals else refs[-1])
    total_ref = totals[0]
    try:
        label, value = total_ref.text.split(':', 1)
        parts = value.split()
        if kind == 'credit':
            if label.strip().lower() != 'credit amount' or len(parts) != 1:
                raise ValueError('Expected signed credit')
            lines.append(CreditMemo(**_base(total_ref, identity, 1, fields.get('barge'), parts[0]),
                                    reference=fields['reference'], released=fields.get('released')))
        elif label.strip().lower() != 'total' or len(parts) != 1:
            if kind != 'freight' or len(parts) != 2 or label.strip().lower() != 'total':
                raise ValueError('Unexpected total columns')
            if decimal(parts[0]) != sum(r.billed_tons for r in lines if r.kind == 'freight'):
                raise ValueError('Freight tons differ from printed total')
        total = cents(parts[-1])
        if 'stated_amount' in fields and cents(fields['stated_amount']) != total:
            raise ValueError('Invoice amount differs from total')
    except ValueError as exc:
        raise Review('Invalid or inconsistent printed total or credit', total_ref) from exc
    _pair(lines)
    validate_lines(lines, total, total_ref)
    _check_scan(doc, [*evidence, total_ref, *(r.source for r in lines)])
    return Invoice(id=identity, vendor=fields['vendor'], number=fields['number'],
                   invoice_date=fields['invoice_date'], contract=fields['contract'], kind=kind,
                   total_cents=total, document_id=doc.digest, filename=doc.name, lines=tuple(lines),
                   header_sources=evidence, total_source=total_ref,
                   ocr_verified=any(p.method == 'OCR' for p in doc.pages))
