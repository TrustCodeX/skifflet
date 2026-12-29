"""Generate a candidate admission file from local, reviewed platform digests."""

import argparse
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "crates/engine"))
import prepare as oci


def candidate(blobs, inputs):
    oci.require(
        isinstance(inputs, dict) and 1 <= len(inputs) <= 8,
        "expected one to eight manifests",
    )
    policy = {}
    for ref, commands in inputs.items():
        oci.require(re.fullmatch(r"oci@sha256:[0-9a-f]{64}", ref), "invalid reference")
        oci.require(
            isinstance(commands, list) and 1 <= len(commands) <= 16, "missing commands"
        )
        for cmd in commands:
            oci.require(
                isinstance(cmd, list)
                and len(cmd) <= 32
                and all(
                    isinstance(a, str) and len(a.encode()) <= 256 and a.isprintable()
                    for a in cmd
                )
                and (not cmd or (cmd[0] and not cmd[0].startswith("--")))
                and len(
                    json.dumps(cmd, ensure_ascii=False, separators=(",", ":")).encode()
                )
                <= 1024,
                "invalid command",
            )
        sha = ref.split(":")[1]
        size = (blobs / sha).lstat().st_size
        oci.require(0 < size <= 65536, "manifest size")
        pin = {"manifest": sha, "size": size}
        source = oci.source(ref, blobs)

        def read(desc, kind, reader=source):
            key = desc["digest"]
            oci.require(re.fullmatch(r"sha256:[0-9a-f]{64}", key), "invalid descriptor")
            oci.require(
                stat.S_ISREG((blobs / key[7:]).lstat().st_mode), "plain blobs required"
            )
            return reader(desc, kind)

        archives = oci.image(ref, pin, read)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            try:
                oci.unpack(archives, root, oci=True)
                tree = oci.tree(root)
            finally:
                for path in [root, *root.rglob("*")]:
                    if not path.is_symlink() and path.is_dir():
                        path.chmod(0o755)
        policy[ref] = {**pin, "tree": tree, "commands": commands}
    return policy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "blobs", type=Path, help="directory of blobs named by bare SHA-256"
    )
    parser.add_argument(
        "requests", type=Path, help="reviewed digest to argument lists (JSON)"
    )
    parser.add_argument("output", type=Path, help="new policy file")
    args = parser.parse_args()
    oci.require(os.geteuid() != 0, "run without privileges")
    policy = candidate(args.blobs, json.loads(args.requests.read_bytes()))
    payload = json.dumps(policy, indent=2) + "\n"
    oci.require(len(payload.encode()) <= 65536, "policy size")
    with args.output.open("x") as f:
        f.write(payload)


if __name__ == "__main__":
    main()
