"""Validate printed evidence only. Do not substitute contract values."""
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
import re

from barge.models import SourceReference


class Review(ValueError):
    def __init__(self, reason: str, source: SourceReference):
        self.source = source
        self.reason = reason
        super().__init__(f'Page {source.page}, source line {source.row} · {reason}')


NUMBER = r'(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)'
MONEY = rf'\$?{NUMBER}\.\d{{2}}'


def decimal(text: str) -> Decimal:
    if not re.fullmatch(rf'\$?{NUMBER}(?:\.\d{{1,6}})?', text) or len(text) > 24:
        raise ValueError('Invalid decimal value')
    return Decimal(text.replace(',', '').removeprefix('$'))


def cents(text: str) -> int:
    text = text.replace('−', '-')
    negative = text.startswith('-') or (text.startswith('(') and text.endswith(')'))
    if negative:
        text = text[1:-1] if text.startswith('(') else text[1:]
    if not re.fullmatch(MONEY, text):
        raise ValueError('Expected a printed amount with two decimal places')
    return int(decimal(text)*100) * (-1 if negative else 1)


def calendar_date(text: str) -> date:
    if not re.fullmatch(r'\d{1,2}/\d{1,2}/(?:\d{2}|\d{4})', text):
        raise ValueError('Invalid date')
    m, d, y = text.split('/')
    return date(int(y) + (2000 if len(y) == 2 else 0), int(m), int(d))


def events(tokens: list[str], issued: date) -> list[datetime]:
    """Yearless events must have a unique ordered interpretation in the prior year."""
    result = []
    for day, clock in zip(tokens[::2], tokens[1::2], strict=True):
        if day.count('/') == 1:
            candidates = []
            for year in (issued.year-1, issued.year):
                try:
                    value = calendar_date(f'{day}/{year}')
                except ValueError:
                    continue
                if timedelta(0) <= issued - value < timedelta(days=365):
                    candidates.append(value)
            if len(candidates) != 1:
                raise ValueError('Unresolved event year')
            value = candidates[0]
        else:
            value = calendar_date(day)
        if not re.fullmatch(r'\d{1,2}:\d{2}', clock):
            raise ValueError('Invalid time')
        event = datetime.combine(value, datetime.strptime(clock, '%H:%M').time())
        if event.date() > issued or (result and event < result[-1]):
            raise ValueError('Events out of order')
        result.append(event)
    return result


def validate_lines(lines, total, source):
    if not lines:
        raise Review('Empty charge table', source)
    if sum(line.billed_cents for line in lines) != total:
        raise Review('Printed total differs from extracted rows', source)
    links = Counter(line.freight_id for line in lines if line.kind == 'fuel')
    for row in lines:
        if row.kind == 'freight' and links[row.id] != 1:
            raise Review('Expected one escalator for this freight row', row.source)
