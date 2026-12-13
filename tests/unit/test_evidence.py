import io
import pytest
from pypdf import PdfWriter
from barge.models import Box
from barge.ingest.files import validate_file, validate_batch
from barge.ingest.pages import extract
from barge.ui.viewer import crop


def sample(width=200, count=1, password=None):
    writer = PdfWriter()
    for _ in range(count):
        writer.add_blank_page(width=width, height=300)
    if password:
        writer.encrypt(password)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_coordinates():
    b = Box(.1, .2, .4, .6)
    assert b.clockwise().pixels(300, 200) == (120, 20, 240, 80)
    assert b.rotate(4).pixels(200, 300) == (20, 60, 80, 180)
    assert b.rotate(1).rotate(3).pixels(200, 300) == b.pixels(200, 300)
    with pytest.raises(ValueError):
        Box(-.1, 0, 1, 1)


def test_crop():
    from PIL import Image
    image = Image.new('RGB', (200, 300), 'white')
    assert crop(image, Box(0, 0, .4, .6), padding=0).size == (80, 180)


@pytest.mark.parametrize('name,data', [
    ('../x.pdf', b'%PDF-'), ('x.pdf', b'invalid'), ('bad.exe', b'%PDF-'),
    ('x.pdf', b'%PDF-' + bytes(20 * 1024**2)),
])
def test_invalid(name, data):
    with pytest.raises(ValueError):
        validate_file(name, data)


@pytest.mark.parametrize('data', [sample(password='lock'), sample(count=21), sample(30000)])
def test_unsafe_pdf(data):
    with pytest.raises(ValueError):
        extract('test.pdf', data)


def test_batch_limits():
    validate_batch([1] * 36)
    for sizes in ([1] * 51, [20 * 1024**2] * 6):
        with pytest.raises(ValueError):
            validate_batch(sizes)


def test_blank_ocr_is_not_success(monkeypatch):
    from barge.ingest import ocr
    from PIL import Image
    monkeypatch.setattr(ocr, 'read', lambda image: ())
    with pytest.raises(ValueError, match='No readable rows'):
        ocr.recognize(Image.new('L', (80, 60)))


def test_highlight_does_not_modify_original():
    from PIL import Image
    from barge.ui.viewer import highlight
    image = Image.new('RGB', (100, 100), 'white')
    marked = highlight(image, Box(.2, .2, .8, .3))
    assert image.getpixel((50, 25)) == (255, 255, 255)
    assert marked.getpixel((50, 25)) != image.getpixel((50, 25))
    assert marked.getpixel((50, 50)) == image.getpixel((50, 50))
