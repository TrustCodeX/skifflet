"""Prepare two pinned Linux/amd64 roots as an unprivileged operator."""

import argparse
import gzip
import hashlib
import io
import json
import os
import stat
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath

PINS = json.loads(Path(__file__).with_name("images.json").read_text())
OCI = "application/vnd.oci.image."
MAX_BYTES = 16 << 20


def require(valid, reason):
    if not valid:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Direct(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def get(url, headers, limit, layer=False):
    client = urllib.request.build_opener(Direct(), urllib.request.ProxyHandler({}))
    try:
        with client.open(
            urllib.request.Request(url, headers=headers), timeout=25
        ) as reply:
            data = reply.read(limit + 1)
            require(
                reply.status == 200 and len(data) <= limit, "invalid registry reply"
            )
            return data
    except urllib.error.HTTPError as error:
        if layer and error.code == 307:
            target = error.headers["Location"]
            parts = urllib.parse.urlsplit(target)
            require(
                parts.scheme == "https"
                and parts.netloc == "production.cloudfront.docker.com",
                "unexpected blob host",
            )
            return get(target, {}, limit)
        raise


def source(name, cache):
    repo = "library/" + name
    token = None

    def read(desc, kind):
        nonlocal token
        key = desc["digest"].removeprefix("sha256:")
        require(
            desc["mediaType"] == OCI + kind
            and len(key) == 64
            and all(c in "0123456789abcdef" for c in key)
            and desc["digest"] == "sha256:" + key
            and 0 < desc["size"] <= 5 << 20,
            "unexpected descriptor",
        )
        if cache:
            with (cache / key).open("rb") as f:
                data = f.read(desc["size"] + 1)
        else:
            if token is None:
                auth = "https://auth.docker.io/token?service=registry.docker.io&scope="
                token = json.loads(
                    get(auth + "repository:" + repo + ":pull", {}, 16384)
                )["token"]
            blob = kind != "manifest.v1+json"
            url = (
                "https://registry-1.docker.io/v2/"
                + repo
                + ("/blobs/" if blob else "/manifests/")
            )
            data = get(
                url + desc["digest"],
                {"Authorization": "Bearer " + token, "Accept": OCI + kind},
                desc["size"],
                blob,
            )
        require(
            len(data) == desc["size"] and digest(data) == key, "descriptor mismatch"
        )
        return data

    return read


def image(name, pin, read):
    manifest = json.loads(
        read(
            {
                "mediaType": OCI + "manifest.v1+json",
                "digest": "sha256:" + pin["manifest"],
                "size": pin["size"],
            },
            "manifest.v1+json",
        )
    )
    require(
        manifest["schemaVersion"] == 2
        and manifest["mediaType"] == OCI + "manifest.v1+json",
        "manifest",
    )
    config = json.loads(read(manifest["config"], "config.v1+json"))
    require((config["os"], config["architecture"]) == ("linux", "amd64"), "platform")
    require(
        config["config"]
        == {
            "Cmd": ["/hello" if name == "hello-world" else "/bin/sh"],
            "WorkingDir": "/",
            "Env": [
                "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
            ],
        },
        "image defaults",
    )
    (layer,) = manifest["layers"]
    packed = read(layer, "layer.v1.tar+gzip")
    with gzip.GzipFile(fileobj=io.BytesIO(packed)) as stream:
        archive = stream.read(MAX_BYTES + 1)
    require(
        len(archive) <= MAX_BYTES
        and config["rootfs"]
        == {"type": "layers", "diff_ids": ["sha256:" + digest(archive)]},
        "diff ID",
    )
    return archive


def link_target(path, target):
    # Store absolute in-image links as relative paths. Never touch a host target.
    parts = [] if target.startswith("/") else list(path.parent.parts)
    for part in target.split("/"):
        if part == "..":
            require(parts, "escaping link")
            parts.pop()
        elif part not in ("", "."):
            parts.append(part)
    require(parts, "invalid link")
    return os.path.relpath("/" + "/".join(parts), "/" + str(path.parent))


def unpack(data, root):
    entries = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        for member in archive:
            path = PurePosixPath(member.name)
            require(
                0 < len(path.parts) <= 32
                and not path.is_absolute()
                and all(p != ".." and not p.startswith(".wh.") for p in path.parts)
                and path not in entries
                and len(entries) < 1024,
                "unsupported path",
            )
            require(
                member.type in (tarfile.REGTYPE, tarfile.DIRTYPE, tarfile.SYMTYPE)
                and not member.mode & 0o6000
                and not member.pax_headers,
                "unsupported metadata",
            )
            entries[path] = member
        # Require explicit directories. Create links last and never write through one.
        for path in entries:
            for parent in list(path.parents)[:-1]:
                require(parent in entries and entries[parent].isdir(), "unsafe parent")
        for mount in ("dev", "proc", "tmp"):
            key = PurePosixPath(mount)
            require(key not in entries or entries[key].isdir(), "mountpoint")
            (root / mount).mkdir()
        for path, member in sorted(entries.items()):
            dest = root / path
            if member.isdir():
                dest.mkdir(exist_ok=True)
            elif member.isfile():
                with dest.open("xb") as out:
                    out.write(archive.extractfile(member).read())
                dest.chmod(member.mode & 0o555)
        for path, member in entries.items():
            if member.issym():
                (root / path).symlink_to(link_target(path, member.linkname))
        for path, member in entries.items():
            if member.isdir():
                (root / path).chmod(member.mode & 0o555)
        for mount in ("dev", "proc", "tmp"):
            (root / mount).chmod(0o555)
        root.chmod(0o555)


def tree(root):
    records = []
    for path in root.rglob("*"):
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            item = "L" + os.readlink(path)
            mode = 0o777
        elif stat.S_ISDIR(mode):
            item = "D"
        else:
            item = "F" + digest(path.read_bytes())
        records.append(f"{path.relative_to(root)}\0{mode & 0o777:o}\0{item}\n")
    return digest("".join(sorted(records)).encode())


def worker(name, offline):
    require(
        os.getuid() == os.geteuid() == 65531
        and os.getgid() == 65531
        and not os.getgroups(),
        "worker credentials",
    )
    pin = PINS[name]
    read = source(name, offline)

    def save(desc, kind):
        data = read(desc, kind)
        with Path(desc["digest"][7:]).open("xb") as blob:
            blob.write(data)
        return data

    archive = image(name, pin, save)
    root = Path("rootfs")
    root.mkdir()
    unpack(archive, root)
    require(tree(root) == pin["tree"], "normalized root mismatch")


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("output", nargs="?", type=Path)
    args.add_argument("--worker", choices=PINS)
    args.add_argument("--offline", type=Path, help="read blobs named by bare SHA-256")
    options = args.parse_args()
    if options.worker:
        return worker(options.worker, options.offline)
    require(options.output is not None, "missing output")
    require(
        os.geteuid() != 0 and not options.output.exists(),
        "use an unprivileged fresh destination",
    )
    with tempfile.TemporaryDirectory(dir=options.output.parent) as staging:
        images = Path(staging) / "images"
        images.mkdir()
        for name, pin in PINS.items():
            root = images / name
            root.mkdir()
            unpack(image(name, pin, source(name, options.offline)), root)
            require(tree(root) == pin["tree"], "root mismatch")
            print(name, pin["manifest"], "verified")
        images.rename(options.output)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, tarfile.TarError) as error:
        raise SystemExit("Image preparation failed: " + type(error).__name__) from None
