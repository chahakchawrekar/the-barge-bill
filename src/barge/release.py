"""Fail closed before binding a port. Mode and pins are deployment settings."""
from pathlib import Path
from urllib.parse import urlsplit
import os, re, subprocess, sys
from base64 import b64decode
import requests
from barge.ledger.baseline import MAX_BYTES, prepare_sessions
from barge.policy import POLICY

from threading import Lock
from time import monotonic
from collections import deque

_lock = Lock()
_recent = deque()


def permit_upload():
    with _lock:
        now = monotonic()
        while _recent and _recent[0] <= now - 60:
            _recent.popleft()
        if len(_recent) >= 30:
            return False
        _recent.append(now)
        return True


def acquire(uri):
    if uri.startswith("/"):
        if uri.endswith(".1.b64"):
            chunks = []
            for path in (uri, uri.removesuffix(".1.b64") + ".2.b64"):
                with Path(path).open("rb") as f:
                    part = f.read(512001)
                if not part.strip() or len(part) > 512000:
                    raise ValueError("Invalid secret part")
                chunks.append(b"".join(part.split()))
            return b64decode(b"".join(chunks), validate=True)
        with Path(uri).open("rb") as f:
            if uri.endswith(".b64"):
                data = f.read(1_000_001)
                if len(data) > 1_000_000:
                    raise ValueError("Secret file too large")
                return b64decode(b"".join(data.split()), validate=True)
            return f.read(MAX_BYTES + 1)
    parsed = urlsplit(uri)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        raise ValueError("Expected a mounted artifact or HTTPS")
    with requests.get(uri, stream=True, allow_redirects=False, timeout=(5, 20)) as response:
        if response.status_code != 200:
            raise ValueError("Baseline unavailable")
        buf = bytearray()
        for chunk in response.iter_content(65536):
            buf.extend(chunk)
            if len(buf) > MAX_BYTES:
                raise ValueError("Artifact too large")
        return bytes(buf)


def prepare():
    if os.environ["POLICY_VERSION"] != POLICY.version:
        raise ValueError("Policy version mismatch")
    pin = os.environ["BASELINE_SHA256"]
    if not re.fullmatch("[a-f0-9]{64}", pin):
        raise ValueError("Missing baseline pin")
    if (
        "eng"
        not in subprocess.check_output(
            ["tesseract", "--list-langs"], text=True, timeout=10
        ).splitlines()
    ):
        raise ValueError("English OCR unavailable")
    data = acquire(os.environ.pop("BASELINE_URI"))
    from barge import release

    release.new_session = prepare_sessions(data, pin)
    os.environ.pop("BARGE_SOURCE_DIR", None)


def main():
    try:
        prepare()
        port = int(os.getenv("PORT", "8501"))
        if not 1 <= port <= 65535:
            raise ValueError("Bad port")
    except Exception:
        sys.exit("Release verification failed. Check the artifact, pin, policy and dependencies.")
    from streamlit.web.cli import main as streamlit

    streamlit(
        args=[
            "run",
            "app.py",
            "--server.address=0.0.0.0",
            f"--server.port={port}",
            "--server.headless=true",
            "--server.fileWatcherType=none",
            "--server.maxUploadSize=20",
            "--server.maxMessageSize=105",
            "--client.showErrorDetails=none",
            "--logger.level=" + os.getenv("LOG_LEVEL", "warning"),
        ],
        prog_name="streamlit",
    )


if __name__ == "__main__":
    main()
