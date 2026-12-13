"""Immutable source evidence and invoice records."""
from dataclasses import dataclass, field
from typing import Annotated, Literal
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


@dataclass(frozen=True)
class Box:
    x0: float
    y0: float
    x1: float
    y1: float

    def __post_init__(self):
        if not (0 <= self.x0 < self.x1 <= 1 and 0 <= self.y0 < self.y1 <= 1):
            raise ValueError('Invalid page coordinates')

    def clockwise(self):
        return Box(1-self.y1, self.x0, 1-self.y0, self.x1)

    def rotate(self, turns):
        result = self
        for _ in range(turns % 4):
            result = result.clockwise()
        return result

    def pixels(self, width, height):
        return (round(self.x0 * width), round(self.y0 * height),
                round(self.x1 * width), round(self.y1 * height))


@dataclass(frozen=True)
class Word:
    text: str
    box: Box
    confidence: float | None = None


@dataclass(frozen=True)
class Row:
    ordinal: int
    words: tuple[Word, ...]

    @property
    def text(self):
        return ' '.join(w.text for w in self.words)

    @property
    def box(self):
        boxes = [w.box for w in self.words]
        return Box(min(b.x0 for b in boxes), min(b.y0 for b in boxes),
                   max(b.x1 for b in boxes), max(b.y1 for b in boxes))


@dataclass(frozen=True)
class Page:
    number: int
    method: Literal['OCR', 'Native']
    rows: tuple[Row, ...]
    turns: int = 0


@dataclass(frozen=True)
class Document:
    name: str
    digest: str
    data: bytes = field(repr=False)
    pages: tuple[Page, ...]
    images: tuple[bytes, ...] = field(default=(),repr=False)


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra='forbid', strict=True)


class SourceReference(Record):
    digest: str
    page: int
    row: int
    text: str
    box: Box
    turns: int
    method: Literal['OCR', 'Native']
    words: tuple[Word, ...]


class InvoiceLine(Record):
    id: str
    invoice_id: str
    ordinal: int
    barge: str | None
    billed_cents: int
    source: SourceReference


class Charge(InvoiceLine):
    barge: str
    rate: Decimal = Field(ge=0)
    billed_cents: int = Field(ge=0)


class TonnageCharge(Charge):
    origin: str
    destination: str
    load: date
    actual_tons: Decimal = Field(gt=0)
    billed_tons: Decimal = Field(gt=0)


class FreightLine(TonnageCharge):
    kind: Literal['freight'] = 'freight'
    unload: date | None


class FuelLine(TonnageCharge):
    kind: Literal['fuel'] = 'fuel'
    freight_id: str


class StorageLine(Charge):
    kind: Literal['storage'] = 'storage'
    fleet_in: datetime
    fleet_out: datetime
    days: int = Field(ge=0)
    destination: str


class DemurrageLine(Charge):
    kind: Literal['demurrage'] = 'demurrage'
    origin: str
    destination: str
    origin_placed: datetime
    origin_released: datetime
    destination_placed: datetime
    destination_released: datetime
    origin_days: int
    destination_days: int
    total_days: int
    free_days: int
    net_days: int


class CreditMemo(InvoiceLine):
    kind: Literal['credit'] = 'credit'
    reference: str
    released: date | None
    billed_cents: int = Field(lt=0)


Line = Annotated[FreightLine | FuelLine | StorageLine | DemurrageLine | CreditMemo,
                 Field(discriminator='kind')]


class Invoice(Record):
    id: str
    vendor: str
    number: str
    invoice_date: date
    kind: Literal['freight', 'demurrage', 'storage', 'credit']
    contract: str
    total_cents: int
    document_id: str
    filename: str
    header_sources: tuple[SourceReference, ...]
    total_source: SourceReference
    lines: tuple[Line, ...] = Field(min_length=1)
    ocr_verified: bool
