"""Replay an older local tag before a real refresh in a fresh trial only."""

import json
import os
from pathlib import Path
import tempfile

BASE = Path("/var/lib/skifflet-v0370")
INDEX = BASE / "tags.json"
OLD = "oci@sha256:2d8a11041a92082ba21e364dec73559ce44f1de69b60fa68315f6d3774e59117"
BUSY = "oci@sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a"


def main():
    if not __debug__ or os.getuid() != 0:
        raise SystemExit("Run as the lab operator with assertions enabled")
    assert not Path("/etc/skifflet-v0370/execution.json").exists()
    assert not list((BASE / "images").glob(".pull-*"))
    prior = json.loads(INDEX.read_bytes())
    assert prior == {"library/alpine:3.21": OLD, "library/busybox:1.37.0-musl": BUSY}
    prior["library/alpine:3.22"] = OLD
    with tempfile.NamedTemporaryFile(dir=BASE, delete=False) as stage:
        os.fchmod(stage.fileno(), 0o400)
        stage.write(json.dumps(prior, sort_keys=True, separators=(",", ":")).encode())
        stage.flush()
        os.fsync(stage.fileno())
    os.replace(stage.name, INDEX)


if __name__ == "__main__":
    main()
