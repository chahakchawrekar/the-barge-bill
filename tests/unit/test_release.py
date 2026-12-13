"""Synthetic release guards. No customer fixtures."""
import pytest
from barge import release
from barge.ingest.files import validate_file, validate_batch, MIB


@pytest.mark.parametrize(
    "uri",
    [
        "http://example.com/seed",
        "https://user:pass@example.com/b",
        "relative",
        "file:///tmp/test",
        "https://example.com/file#inline",
    ],
)
def test_invalid_artifact_locations(uri):
    with pytest.raises(ValueError):
        release.acquire(uri)


def test_mounted_bundle_and_policy_guard(tmp_path, monkeypatch):
    bundle = tmp_path / "artifact"
    bundle.write_bytes(b"fixture")
    assert release.acquire(str(bundle)) == b"fixture"
    monkeypatch.setenv("POLICY_VERSION", "wrong")
    with pytest.raises(ValueError, match="Policy"):
        release.prepare()


def test_rate_limit_expires(monkeypatch):
    from collections import deque

    monkeypatch.setattr(release, "_recent", deque())
    monkeypatch.setattr(release, "monotonic", lambda: 1)
    assert all(release.permit_upload() for _ in range(30))
    assert not release.permit_upload()
    monkeypatch.setattr(release, "monotonic", lambda: 61)
    assert release.permit_upload()


def test_guard_limits(monkeypatch):
    monkeypatch.setenv("MAX_FILE_MB", "500")
    monkeypatch.setenv("MAX_BATCH_MB", "500")
    with pytest.raises(ValueError):
        validate_file("invoice.pdf", b"%PDF-" + bytes(20 * MIB))
    with pytest.raises(ValueError):
        validate_batch([101 * MIB])
    with pytest.raises(ValueError):
        validate_file("   invoice.pdf", b"%PDF-")


def test_secret_file(tmp_path):
    secret = tmp_path / "baseline.b64"
    secret.write_bytes(b"YWJj\n")
    assert release.acquire(str(secret)) == b"abc"
    secret.write_bytes(b"not!valid")
    with pytest.raises(ValueError):
        release.acquire(str(secret))


def test_split_secret_requires_both_parts(tmp_path):
    first = tmp_path / "baseline.1.b64"
    first.write_bytes(b"YWJj\n")
    with pytest.raises(FileNotFoundError):
        release.acquire(str(first))
    second = tmp_path / "baseline.2.b64"
    second.write_bytes(b"ZGVm\n")
    assert release.acquire(str(first)) == b"abcdef"
