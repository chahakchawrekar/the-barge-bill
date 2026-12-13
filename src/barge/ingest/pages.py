"""Extract visual lines only. Financial parsing belongs to a later stage."""
from io import BytesIO
from math import ceil
from threading import Lock,BoundedSemaphore

import pdfplumber
import pypdfium2 as pdfium
from pypdf import PdfReader

from barge.ingest.files import MAX_PAGES, MAX_PIXELS, validate_file
from barge.ingest.ocr import recognize
from barge.models import Box, Document, Page, Row, Word

_PDFIUM = Lock()  # PDFium cannot safely serve concurrent calls in one process.


def render(data, number, turns=0, dpi=144):
    with _PDFIUM, pdfium.PdfDocument(data) as pdf:
        page = pdf[number - 1]
        try:
            w, h = page.get_size()
            scale = dpi / 72
            if min(w, h) <= 0 or ceil(w * scale) * ceil(h * scale) > MAX_PIXELS:
                raise ValueError('Page exceeds the render limit.')
            bitmap = page.render(scale=scale, rotation=turns * 90)
            try:
                return bitmap.to_pil().convert('RGB').copy()
            finally:
                bitmap.close()
        finally:
            page.close()


def preflight(data):
    pdf = PdfReader(BytesIO(data))
    if pdf.is_encrypted:
        raise ValueError('Encrypted PDF. Upload an unlocked copy.')
    if not 1 <= len(pdf.pages) <= MAX_PAGES:
        raise ValueError('Choose a PDF with 1 to 20 pages.')
    root = pdf.root_object
    if any(k in root for k in ('/OpenAction', '/AA', '/AcroForm')) or any(
        k in root.get('/Names', {}) for k in ('/JavaScript', '/EmbeddedFiles')
    ):
        raise ValueError('Interactive content detected. Upload a flattened copy.')
    for page in pdf.pages:
        w, h = float(page.mediabox.width), float(page.mediabox.height)
        if min(w, h) <= 0 or ceil(w * 300/72) * ceil(h * 300/72) > MAX_PIXELS:
            raise ValueError('Page exceeds the 25 megapixel limit.')
        if '/AA' in page or page.get('/Annots'):
            raise ValueError('Annotations detected. Upload a flattened copy.')


def native_rows(page):
    left, top, _, _ = page.bbox
    words = []
    for item in page.extract_words():
        x0, x1 = [(item[k]-left)/page.width for k in ('x0', 'x1')]
        y0, y1 = [(item[k]-top)/page.height for k in ('top', 'bottom')]
        if 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1:
            words.append(Word(item['text'], Box(x0, y0, x1, y1)))

    def center(w):
        return (w.box.y0 + w.box.y1) / 2

    lines = []
    for word in sorted(words, key=center):
        if not lines or center(word) - center(lines[-1][0]) > .5*(word.box.y1-word.box.y0):
            lines.append([])
        lines[-1].append(word)
    return tuple(Row(i, tuple(sorted(line, key=lambda w: w.box.x0)))
                 for i, line in enumerate(lines, 1))


_SLOTS=BoundedSemaphore(1)

def extract(name,data):
    if not _SLOTS.acquire(timeout=5):
        raise ValueError("Processing capacity reached. Retry this file shortly.")
    try:
        return _extract(name,data)
    finally:
        _SLOTS.release()

def _extract(name, data):
    digest = validate_file(name, data)
    preflight(data)
    pages = []
    with pdfplumber.open(BytesIO(data)) as pdf:
        for n, page in enumerate(pdf.pages, 1):
            large_raster = any(i['width'] * i['height'] >= .12 * page.width * page.height
                               for i in page.images)
            if large_raster or page.rotation or page.cropbox != page.mediabox or len(page.chars) < 25:
                rows, turns = recognize(render(data, n, dpi=300))
                pages.append(Page(n, 'OCR', rows, turns))
            else:
                rows = native_rows(page)
                if not rows:
                    raise ValueError('No readable rows on page ' + str(n))
                pages.append(Page(n, 'Native', rows))
    return Document(name, digest, data, tuple(pages))
