"""Copy a fixed, reviewed offline fixture into a fresh private store."""

import json
import os
from pathlib import Path
import subprocess

PREVIOUS = Path("/var/lib/skifflet-v0370")
STATE = Path("/var/lib/skifflet-v0380")
EXPECTED = {
    "library/alpine:3.21": "2d8a11041a92082ba21e364dec73559ce44f1de69b60fa68315f6d3774e59117",
    "library/alpine:3.22": "9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63",
    "library/busybox:1.37.0-musl": "47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a",
}


def snapshot():
    cli = "/opt/skifflet-v0370/skifflet"

    def query(*args):
        return json.loads(subprocess.check_output([cli, *args, "--json"]))

    if query("policy", "show")["state"] != "locked":
        raise SystemExit("Source must be locked")
    items = query("images")["items"]
    tags = {name: "oci@sha256:" + pin for name, pin in EXPECTED.items()}
    if len(items) != len(tags) or {r["tag"]: r["image"] for r in items} != tags:
        raise SystemExit("Source inventory differs from reviewed fixture")
    if json.loads((PREVIOUS / "tags.json").read_bytes()) != tags:
        raise SystemExit("Unexpected source bindings")
    return items, tags


def main():
    if os.getuid() != 0:
        raise SystemExit("Requires the guest operator")
    for parent in (PREVIOUS, PREVIOUS / "images", STATE):
        if parent.is_symlink() or not parent.is_dir() or parent.stat().st_uid or parent.stat().st_mode & 0o077:
            raise SystemExit("Expected private root-owned stores")
    before, tags = snapshot()
    dest = STATE / "images"
    dest.mkdir(mode=0o700)
    for digest in EXPECTED.values():
        src = PREVIOUS / "images" / ("oci-" + digest)
        if src.is_symlink() or not src.is_dir() or src.stat().st_uid:
            raise SystemExit("Unsafe source")
        subprocess.run(["/usr/bin/cp", "-a", "--reflink=never", "--", src, dest], check=True)
        if src.samefile(dest / src.name):
            raise SystemExit("Shared image directory")
    if (before, tags) != snapshot():
        raise SystemExit("Source changed during copy")
    # Only the copy loses this tag. The untagged revision exercises prune.
    del tags["library/alpine:3.21"]
    with (STATE / "tags.json").open("x") as f:
        os.fchmod(f.fileno(), 0o400)
        json.dump(tags, f, sort_keys=True, separators=(",", ":"))
        f.flush()
        os.fsync(f.fileno())


if __name__ == "__main__":
    main()
