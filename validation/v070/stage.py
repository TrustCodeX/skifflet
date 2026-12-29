"""Build the reviewed offline image set without executing any image code."""

import argparse
import gzip
import io
import json
import os
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "crates/engine"))
import prepare as oci
from admit import candidate

# Linux amd64 platform manifests, independent of the moving tags.
SOURCES = {
    "busybox": (
        "47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a",
        608,
        "57b7fd025099eafe0706735f17ffc61cb34736639deaf340dc552ddf1d8e1c2c",
    ),
    "alpine": (
        "644c1ad8fc45cc581ab1b5ea7ec1bebc9b037fd4801ad697ca124deb3f9c9332",
        1022,
        "36e163f74854d6d5de106c9f730cc6e41ad39f0991d2681dda4afbfc829027ca",
    ),
}
COMMANDS = {
    "busybox": [["echo", "generic busybox"], ["id", "-u"], ["sleep", "5"]],
    "alpine": [["/bin/cat", "/etc/alpine-release"], ["id", "-u"]],
    "layered": [[], ["pwd"], ["env"], ["false"], ["sleep", "5"]],
}


def store(blobs, raw):
    path = blobs / oci.digest(raw)
    if path.exists():
        oci.require(path.read_bytes() == raw, "different content")
    else:
        with path.open("xb") as f:
            f.write(raw)
    return path.name


def ingest(name, offline, blobs):
    sha, size, tree = SOURCES[name]
    pin = {"manifest": sha, "size": size, "tree": tree}
    read = oci.source(name, offline)

    def save(desc, kind):
        raw = read(desc, kind)
        store(blobs, raw)
        return raw

    oci.image("oci@sha256:" + sha, pin, save)
    return pin


def descriptor(blobs, kind, data):
    if isinstance(data, dict):
        data = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    return {
        "mediaType": oci.OCI + kind,
        "digest": "sha256:" + store(blobs, data),
        "size": len(data),
    }


def layered(blobs, base):
    manifest = json.loads((blobs / base["manifest"]).read_bytes())
    config = json.loads((blobs / manifest["config"]["digest"][7:]).read_bytes())
    data = io.BytesIO()
    with tarfile.open(mode="w", fileobj=data, format=tarfile.USTAR_FORMAT) as archive:
        directory = tarfile.TarInfo("work")
        directory.type = tarfile.DIRTYPE
        directory.mode = 0o755
        archive.addfile(directory)
        message = b"created after compilation\n"
        file = tarfile.TarInfo("work/message")
        file.mtime = 1
        file.size = len(message)
        archive.addfile(file, io.BytesIO(message))
    raw = data.getvalue()
    config["rootfs"]["diff_ids"].append("sha256:" + oci.digest(raw))
    config["config"] = {
        "Entrypoint": ["busybox"],
        "Cmd": ["cat", "message"],
        "Env": ["PATH=/bin", "TRIAL=layered"],
        "WorkingDir": "/work",
        "User": "65532:65532",
    }
    config.pop("history", None)
    manifest["config"] = descriptor(blobs, "config.v1+json", config)
    manifest["layers"].append(
        descriptor(blobs, "layer.v1.tar+gzip", gzip.compress(raw, mtime=0))
    )
    desc = descriptor(blobs, "manifest.v1+json", manifest)
    return {"manifest": desc["digest"][7:], "size": desc["size"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--offline", type=Path)
    args = parser.parse_args()
    oci.require(os.geteuid() != 0, "run without privileges")
    args.output.mkdir(mode=0o700)
    blobs = args.output / "blobs"
    blobs.mkdir()
    pins = {name: ingest(name, args.offline, blobs) for name in SOURCES}
    pins["layered"] = layered(blobs, pins["alpine"])
    cases = {name: "oci@sha256:" + pin["manifest"] for name, pin in pins.items()}
    requests = {ref: COMMANDS[name] for name, ref in cases.items()}
    policy = candidate(blobs, requests)
    for name, ref in cases.items():
        actual = policy[ref]["tree"]
        oci.require(pins[name].get("tree", actual) == actual, "tree mismatch")
        print(name, ref, actual)
    for file, doc in [
        ("oci.json", policy),
        ("cases.json", cases),
        ("requests.json", requests),
    ]:
        (args.output / file).write_text(json.dumps(doc, indent=2) + "\n")


if __name__ == "__main__":
    main()
