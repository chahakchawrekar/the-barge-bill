"""Read-only Docker save stream. Don't extract image files onto the operator's disk."""
import sys, tarfile, json, re

layers = set()
files = set()
with tarfile.open(fileobj=sys.stdin.buffer, mode="r|*") as archive:
    for blob in archive:
        if not blob.isfile():
            continue
        stream = archive.extractfile(blob)
        if blob.name == "manifest.json":
            expected = set(json.load(stream)[0]["Layers"])
            continue
        if not blob.name.startswith("blobs/") and not blob.name.endswith("layer.tar"):
            continue
        try:
            layer = tarfile.open(fileobj=stream, mode="r|*")
        except tarfile.ReadError:
            continue
        layers.add(blob.name)
        for item in layer:
            name = item.name.removeprefix("./")
            if not item.isfile() or not name.startswith("app/") or name.startswith("app/.venv/"):
                continue
            if not re.fullmatch(
                r"app/(Dockerfile|app\.py|pyproject\.toml|uv\.lock|config/(contracts|holidays|clients)\.toml|src/barge/[\w/]+\.py)",
                name,
            ):
                raise ValueError("Unapproved application file in layer: " + name)
            files.add(name)
        layer.close()
if not expected or not expected.issubset(layers) or "app/app.py" not in files:
    raise ValueError("Incomplete layer audit")
print("Checked", len(expected), "layers and", len(files), "application files")
