"""Build private local amd64 images from the previously verified offline inputs."""

import gzip
import io
import json
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "v0160"), str(HERE.parents[1] / "crates/engine")]
import images
import prepare


def server(name, src, dst):
    def read(key):
        data = (src / key).read_bytes()
        assert images.sha(data) == key
        return data

    def blob(desc, kind):
        assert desc["mediaType"] == prepare.OCI + kind
        data = read(desc["digest"][7:])
        assert len(data) == desc["size"]
        return data

    def save(data, kind):
        if isinstance(data, dict):
            data = json.dumps(data, sort_keys=True).encode()
        key = images.sha(data)
        (dst / key).write_bytes(data)
        return {
            "digest": "sha256:" + key,
            "size": len(data),
            "mediaType": prepare.OCI + kind,
        }

    manifest = json.loads(read(prepare.PINS[name]["manifest"]))
    meta = json.loads(blob(manifest["config"], "config.v1+json"))
    files = prepare.server_files(name, manifest["layers"], meta["rootfs"], blob)
    if name == "redis":
        files["verify"] = (dst.parent / "billing").read_bytes()
        program = "/usr/local/bin/redis-server"
    else:
        files["etc/site.conf"] = (HERE / "nginx.conf").read_bytes()
        program = "/usr/sbin/nginx"
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w", format=tarfile.USTAR_FORMAT) as layer:
        dirs = {"etc", "dev", "proc", "tmp", "run", "sys", "var"}
        for filename in files:
            dirs.update(str(p) for p in Path(filename).parents if str(p) != ".")
        for path in sorted(dirs):
            info = tarfile.TarInfo(path)
            info.type = tarfile.DIRTYPE
            info.mode = 0o555
            layer.addfile(info)
        for path, content in sorted(files.items()):
            info = tarfile.TarInfo(path)
            info.size = len(content)
            info.mode = 0o555
            layer.addfile(info, io.BytesIO(content))
    raw = data.getvalue()
    config = {
        "architecture": "amd64",
        "os": "linux",
        "rootfs": {"type": "layers", "diff_ids": ["sha256:" + images.sha(raw)]},
        "config": {
            "User": "65528:65528",
            "Entrypoint": [program],
            "Env": ["PATH=/usr/bin:/bin"],
        },
    }
    result = {
        "schemaVersion": 2,
        "mediaType": prepare.OCI + "manifest.v1+json",
        "config": save(config, "config.v1+json"),
        "layers": [save(gzip.compress(raw, mtime=0), "layer.v1.tar+gzip")],
    }
    return "fixture/" + name + "@" + save(result, "manifest.v1+json")["digest"]


def api_only(src, dst, ref):
    """Reuse the v0.16 layers with an API-specific OCI configuration."""

    def read(digest):
        data = (src / digest.removeprefix("sha256:")).read_bytes()
        assert "sha256:" + images.sha(data) == digest
        return data

    def save(value):
        data = json.dumps(value, sort_keys=True).encode()
        key = images.sha(data)
        (dst / key).write_bytes(data)
        return "sha256:" + key, len(data)

    assert ref.startswith("fixture/billing@sha256:")
    manifest = json.loads(read(ref.split("@")[1]))
    for layer in manifest["layers"]:
        assert len(read(layer["digest"])) == layer["size"]
    cfg = manifest["config"]
    config = json.loads(read(cfg["digest"]))
    config["config"] = {
        "User": "65532:65532",
        "Entrypoint": ["/billing"],
        "Env": ["PATH=/usr/local/bin:/usr/bin:/bin"],
    }
    cfg["digest"], cfg["size"] = save(config)
    return "fixture/billing@" + save(manifest)[0]


if __name__ == "__main__":
    base, servers, out, old = map(Path, sys.argv[1:])
    out.mkdir(exist_ok=True)
    # Topological launch order is cache, db, api and edge.
    init = (
        (HERE.parent / "v0150/init.sh")
        .read_bytes()
        .replace(b"10.42.0.3/32", b"10.42.0.4/32")
    )
    print(images.build(base, out, "billing", init=init))
    for service in ("redis", "nginx"):
        print(server(service, servers, out))
    print(api_only(old / "blobs", out, (old / "refs").read_text().splitlines()[0]))
