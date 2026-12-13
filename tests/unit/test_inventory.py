import pytest
from openpyxl import Workbook
from tools.inventory import capture, compare, save


def test_detects_drift_and_ignores_only_metadata(tmp_path):
    a = tmp_path / 'one.pdf'
    a.write_bytes(b'123')
    b = tmp_path / 'two.pdf'
    b.write_bytes(b'456')
    before = capture(tmp_path)
    (tmp_path / '.DS_Store').touch()
    assert not compare(before, capture(tmp_path))
    a.write_bytes(b'124')
    b.unlink()
    (tmp_path / '.extra').touch()
    assert set(compare(before, capture(tmp_path))) == {
        'changed: one.pdf', 'missing: two.pdf', 'added: .extra'
    }


def test_duplicate_names(tmp_path):
    for folder, name in [('a', 'File.pdf'), ('b', 'file.PDF')]:
        (tmp_path / folder).mkdir()
        (tmp_path / folder / name).touch()
    with pytest.raises(ValueError, match='duplicate'):
        capture(tmp_path)


def test_links_refused(tmp_path):
    (tmp_path / 'link').symlink_to(tmp_path)
    with pytest.raises(ValueError, match='symlink'):
        capture(tmp_path)


def test_snapshot_never_overwritten(tmp_path):
    target = tmp_path / 'manifest.json'
    save(target, {'files': {}})
    with pytest.raises(FileExistsError):
        save(target, {})


def test_sheet_and_csv_schema(tmp_path):
    book = Workbook()
    book.active.append(['Header', 'Value'])
    book.active.append(['a', 1])
    book.save(tmp_path / 'one.xlsx')
    (tmp_path / 'two.csv').write_text('Name,Value\na,1\n')
    before = capture(tmp_path)['files']
    book.active['A1'] = 'Other'
    book.save(tmp_path / 'one.xlsx')
    (tmp_path / 'two.csv').write_text('Other,Value\na,1\n')
    after = capture(tmp_path)['files']
    for name in before:
        assert before[name]['schema_sha256'] != after[name]['schema_sha256']


def test_empty_root(tmp_path):
    with pytest.raises(ValueError):
        capture(tmp_path)
