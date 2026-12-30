"""Build two local Linux amd64 fixtures from independently verified OCI blobs."""

import gzip
import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path

BASE = "a21b89cba8b1d2fde2c32d6bf5b50d540ab370ac05e93dfc63ad36a8893341ae"
HERE = Path(__file__).resolve().parent


def sha(data):
    return hashlib.sha256(data).hexdigest()


def build(src, dest, role, seed=False, init=None):
    def read(key):
        data = (src / key).read_bytes()
        assert sha(data) == key
        return data

    def save(data, kind):
        key = sha(data)
        (dest / key).write_bytes(data)
        return {
            "size": len(data),
            "digest": "sha256:" + key,
            "mediaType": "application/vnd.oci.image." + kind,
        }

    manifest = json.loads(read(BASE))
    config = json.loads(read(manifest["config"]["digest"][7:]))
    raw = io.BytesIO()
    files = {role: (dest.parent / role).read_bytes()}
    if role == "billing":
        files["init.sh"] = init or (HERE.parent / "v0150/init.sh").read_bytes()
        config["config"]["Entrypoint"] = ["/billing"]
        config["config"]["Cmd"] = []
    else:
        manifest["layers"] = manifest["layers"][:1]
        config["rootfs"]["diff_ids"] = config["rootfs"]["diff_ids"][:1]
        config["config"] = {
            "User": "65528:65528",
            "Entrypoint": ["/inventory"],
            "Cmd": ["stock"],
            "Env": ["PATH=/bin:/usr/bin", "QUANTITY=1"],
            "Healthcheck": {
                "Test": ["CMD", "/inventory", "check"],
                "Interval": 1000000000,
                "Timeout": 1000000000,
                "Retries": 2,
            },
        }
    config.pop("history", None)
    for layer in manifest["layers"]:
        key = layer["digest"][7:]
        data = read(key)
        if not (dest / key).exists():
            (dest / key).write_bytes(data)
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as layer:
        if seed:
            parent = tarfile.TarInfo("records")
            parent.type = tarfile.DIRTYPE
            parent.mode = 0o555
            layer.addfile(parent)
            files["records/origin"] = b"from-image\n"
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.mode = 0o555
            info.size = len(data)
            layer.addfile(info, io.BytesIO(data))
    config["rootfs"]["diff_ids"].append("sha256:" + sha(raw.getvalue()))
    manifest["layers"].append(
        save(gzip.compress(raw.getvalue(), mtime=0), "layer.v1.tar+gzip")
    )
    manifest["config"] = save(
        json.dumps(config, sort_keys=True).encode(), "config.v1+json"
    )
    return (
        "fixture/"
        + role
        + "@"
        + save(json.dumps(manifest, sort_keys=True).encode(), "manifest.v1+json")[
            "digest"
        ]
    )


if __name__ == "__main__":
    base, out = map(Path, sys.argv[1:])
    out.mkdir(exist_ok=True)
    for role in ("billing", "inventory"):
        print(build(base, out, role))
