"""Local Tesseract TSV. Transmit page pixels via pipes, never via a service."""
import csv
from io import BytesIO, StringIO
import os
from statistics import mean
import subprocess

from barge.models import Box, Row, Word


def read(image):
    buf = BytesIO()
    image.convert('L').save(buf, format='PNG')
    try:
        result = subprocess.run(
            ['tesseract', 'stdin', 'stdout', '-l', 'eng', '--dpi', '300', '--psm', '6', 'tsv'],
            input=buf.getvalue(), capture_output=True, check=True, timeout=min(30,max(1,int(os.getenv("OCR_TIMEOUT_SECONDS","30")))),
            env={k:v for k,v in os.environ.items() if k in ('PATH','TESSDATA_PREFIX','LANG','LD_LIBRARY_PATH','DYLD_LIBRARY_PATH')} | {'OMP_THREAD_LIMIT':'1'})
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError('Local OCR unavailable or timed out. Check Tesseract and English data.') from exc
    groups = {}
    for token in csv.DictReader(StringIO(result.stdout.decode()), delimiter='\t', quoting=csv.QUOTE_NONE):
        text = token['text'].strip()
        if token['level'] != '5' or not text:
            continue
        x, y, w, h = (int(token[k]) for k in ('left', 'top', 'width', 'height'))
        if w and h:
            box = Box(x/image.width, y/image.height, (x+w)/image.width, (y+h)/image.height)
            key = tuple(token[k] for k in ('block_num', 'par_num', 'line_num'))
            groups.setdefault(key, []).append(Word(text, box, float(token['conf'])))
    return tuple(Row(i, tuple(words)) for i, words in enumerate(groups.values(), 1))


def recognize(image):
    best = (0, (), 0)
    for turns in (0, 3, 1, 2):
        rows = read(image.rotate(-90 * turns, expand=True) if turns else image)
        words = [w for line in rows for w in line.words]
        if not words:
            continue
        quality = mean(w.confidence for w in words)
        score = quality * min(len(words), 15)
        if score > best[0]:
            best = (score, rows, turns)
        if quality >= 78 and len(words) >= 15:
            break
    if best[0] < 100:
        raise ValueError('No readable rows. Review the scan or upload a clearer PDF.')
    return best[1], best[2]
