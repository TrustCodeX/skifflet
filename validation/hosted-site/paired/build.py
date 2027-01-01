"""Build two private offline inputs per guest. Never fetch an image."""

import gzip
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OCI = "application/vnd.oci.image."


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def build(root, guest, role):
    label = guest + "-" + role
    out = root / guest / role
    blobs = out / "blobs"
    blobs.mkdir(parents=True)
    program = out / "site"
    args = [
        "rustc",
        "--edition=2021",
        "--target=x86_64-unknown-linux-musl",
        "-C",
        "linker=rust-lld",
        "-C",
        "opt-level=s",
        "-C",
        "panic=abort",
        "-C",
        "strip=symbols",
        "-D",
        "warnings",
        "-o",
        program,
        ROOT / "site.rs",
    ]
    if role == "diagnostic":
        args.extend(["--cfg", "diagnostic"])
    subprocess.run(args, env=dict(os.environ, LABEL=label), check=True)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        for name, data in (
            ("etc", None),
            ("own", label.encode()),
            ("site", program.read_bytes()),
        ):
            entry = tarfile.TarInfo(name)
            entry.mode = 0o444 if name == "own" else 0o555
            if data is None:
                entry.type = tarfile.DIRTYPE
                tf.addfile(entry)
            else:
                entry.size = len(data)
                tf.addfile(entry, io.BytesIO(data))
    program.unlink()

    def put(data, kind):
        digest = sha(data)
        (blobs / digest).write_bytes(data)
        return {
            "mediaType": OCI + kind,
            "digest": "sha256:" + digest,
            "size": len(data),
        }

    raw = buf.getvalue()
    cfg = {
        "os": "linux",
        "architecture": "amd64",
        "config": {"Entrypoint": ["/site"], "User": "65532:65532", "WorkingDir": "/"},
        "rootfs": {"type": "layers", "diff_ids": ["sha256:" + sha(raw)]},
    }
    manifest = {
        "schemaVersion": 2,
        "mediaType": OCI + "manifest.v1+json",
        "config": put(encode(cfg), "config.v1+json"),
        "layers": [put(gzip.compress(raw, mtime=0), "layer.v1.tar+gzip")],
    }
    ref = "fixture/site@" + put(encode(manifest), "manifest.v1+json")["digest"]
    project = "sample" + guest
    (out / "hub.json").write_bytes(
        encode({"hosted_site": {"project": project, "image": ref}})
    )
    template = (ROOT.parent / "site.yaml").read_text()
    (out / "site.yaml").write_text(
        template.replace("name: sample", "name: " + project).replace(
            "example/site@sha256:" + "a" * 64, ref
        )
    )
    print(label, ref)


if __name__ == "__main__":
    for guest in ("a", "b"):
        for role in ("static", "diagnostic"):
            build(Path(sys.argv[1]), guest, role)
