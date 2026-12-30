"""Derive a Docker OCI archive and Skifflet flat store from the same pinned inputs."""

import gzip
import hashlib
import io
import json
import re
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OCI = "application/vnd.oci.image."


def sha(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def append_layer(name, probe):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        if name == "billing":
            info = tarfile.TarInfo("data")
            info.type = tarfile.DIRTYPE
            info.uid = info.gid = 70
            info.mode = 0o700
            tar.addfile(info)
            targets = [probe, HERE / "database.sh"]
        else:
            targets = [probe]
        for path in targets:
            info = tarfile.TarInfo(path.name)
            contents = path.read_bytes()
            info.mode = 0o555
            info.size = len(contents)
            tar.addfile(info, io.BytesIO(contents))
    return raw.getvalue()


def build(src, out):
    dst = out / "blobs"
    dst.mkdir()

    def read(digest, size=None):
        if not re.fullmatch("sha256:[a-f0-9]{64}", digest):
            raise ValueError("invalid digest")
        data = (src / digest[7:]).read_bytes()
        if digest != sha(data) or (size is not None and len(data) != size):
            raise ValueError("unverified input")
        return data

    def save(data, kind):
        if isinstance(data, dict):
            data = json.dumps(data, sort_keys=True).encode()
        digest = sha(data)
        (dst / digest[7:]).write_bytes(data)
        return {"digest": digest, "size": len(data), "mediaType": OCI + kind}

    index = {"schemaVersion": 2, "manifests": []}
    old = (HERE.parent / "v0200/shop.yaml").read_text()
    refs = dict(re.findall(r'image: "fixture/(\w+)@(sha256:[a-f0-9]{64})"', old))
    for name in ("billing", "redis", "nginx"):
        original = read(refs[name])
        m = json.loads(original)
        for layer in m["layers"]:
            data = read(layer["digest"], layer["size"])
            (dst / layer["digest"][7:]).write_bytes(data)
        cfg = m["config"]
        data = read(cfg["digest"], cfg["size"])
        if name == "redis":
            (dst / cfg["digest"][7:]).write_bytes(data)
            desc = save(original, "manifest.v1+json")
        else:
            c = json.loads(data)
            if name == "nginx":
                c["config"]["Entrypoint"] = ["/probe"]
            raw = append_layer(name, out / "probe")
            c["rootfs"]["diff_ids"].append(sha(raw))
            m["layers"].append(save(gzip.compress(raw, mtime=0), "layer.v1.tar+gzip"))
            m["config"] = save(c, "config.v1+json")
            desc = save(m, "manifest.v1+json")
        tag = f"fixture/{name}:trial"
        desc["platform"] = {"architecture": "amd64", "os": "linux"}
        desc["annotations"] = {
            "io.containerd.image.name": "docker.io/" + tag,
            "org.opencontainers.image.ref.name": tag,
        }
        index["manifests"].append(desc)
        print(f"fixture/{name}@" + desc["digest"])
    (out / "index.json").write_text(json.dumps(index))
    (out / "oci-layout").write_text('{"imageLayoutVersion":"1.0.0"}')


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
