import hashlib
import os

MIB = 1024**2
MAX_PAGES = 20
MAX_PIXELS = 25_000_000


def validate_batch(sizes):
    if len(sizes) > 50 or sum(sizes) > min(100,max(1,int(os.getenv('MAX_BATCH_MB','100')))) * MIB:
        raise ValueError('Choose up to 50 files totaling at most 100 MB.')


def validate_file(name, data):
    if len(name)>220 or name!=name.strip() or not name.lower().endswith('.pdf') or any(c in name for c in '/\\') or not name.isprintable():
        raise ValueError('Choose a PDF with a plain filename.')
    if len(data) > min(20,max(1,int(os.getenv('MAX_FILE_MB','20')))) * MIB:
        raise ValueError('This file exceeds 20 MB.')
    if not data.startswith(b'%PDF-'):
        raise ValueError('Missing PDF signature.')
    return hashlib.sha256(data).hexdigest()
