"""Record or verify an immutable local source pack. No invoice parsing."""
import argparse
import csv
from hashlib import file_digest, sha256
import json
from pathlib import Path
import unicodedata

from openpyxl import load_workbook


def schema(path):
    if path.suffix.lower() == '.csv':
        with path.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.reader(stream, strict=True)
            header = next(reader, None)
            if not header:
                raise ValueError(f'empty CSV: {path}')
            count = 0
            for row in reader:
                if len(row) != len(header):
                    raise ValueError(f'ragged CSV: {path} row {reader.line_num}')
                count += 1
            return {'header': header, 'rows': count}
    if path.suffix.lower() == '.xlsx':
        book = load_workbook(path, read_only=True, data_only=False)
        try:
            sheets = []
            for sheet in book:
                # Preserve labels for multi-row headers and fingerprint cell types.
                types = sha256()
                labels = []
                for index, row in enumerate(sheet.rows, 1):
                    types.update(bytes(''.join(c.data_type if c.value is not None else '-'
                                               for c in row) + '\n', 'ascii'))
                    if index <= 3:
                        labels.append([c.value if c.data_type == 's' else None for c in row])
                sheets.append(dict(name=sheet.title, rows=sheet.max_row,
                                   columns=sheet.max_column, labels=labels,
                                   types_sha256=types.hexdigest()))
            return sheets
        finally:
            book.close()


def capture(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError('need a real source directory')
    files, names = {}, {}
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise ValueError(f'symlink refused: {path}')
        if path.is_dir() or path.name == '.DS_Store':
            continue
        if not path.is_file():
            raise ValueError(f'non-regular file: {path}')
        relative = path.relative_to(root).as_posix()
        key = unicodedata.normalize('NFC', path.name).casefold()
        if key in names:
            raise ValueError(f'duplicate filename: {relative} and {names[key]}')
        names[key] = relative
        with path.open('rb') as stream:
            digest = file_digest(stream, 'sha256').hexdigest()
        item = dict(sha256=digest, size=path.stat().st_size)
        shape = schema(path)
        if shape is not None:
            item['schema'] = shape
            item['schema_sha256'] = sha256(json.dumps(shape, sort_keys=True).encode()).hexdigest()
        files[relative] = item
    if not files:
        raise ValueError('empty source directory')
    return {'version': 1, 'files': files}


def compare(expected, actual):
    if expected['version'] != actual['version']:
        raise ValueError('manifest version mismatch')
    a, b = expected['files'], actual['files']
    errors = []
    for name in sorted(a.keys() | b.keys()):
        if name not in a:
            errors.append(f'added: {name}')
        elif name not in b:
            errors.append(f'missing: {name}')
        elif a[name] != b[name]:
            errors.append(f'changed: {name}')
    return errors


def save(target, data):
    with target.open('x', encoding='utf-8') as stream:
        json.dump(data, stream, indent=2, sort_keys=True)
        stream.write('\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--record', action='store_true', help='create once, never replace')
    args = parser.parse_args()
    try:
        if args.manifest.resolve().is_relative_to(args.root.resolve()):
            parser.error('manifest must be outside the source directory')
        current = capture(args.root)
        if args.record:
            save(args.manifest, current)
        else:
            errors = compare(json.loads(args.manifest.read_text()), current)
            if errors:
                parser.exit(1, '\n'.join(errors) + '\n')
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        parser.error(str(exc))
    print('Recorded' if args.record else 'Verified', len(current['files']), 'files')


if __name__ == '__main__':
    main()
