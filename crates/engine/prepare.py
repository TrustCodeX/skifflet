"""Prepare reviewed Linux/amd64 roots as an unprivileged operator."""

import argparse
import gzip
import hashlib
import io
import json
import os
import re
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
APP_PACKED = 128 << 20
APP_EXPANDED = 384 << 20
APP_ENTRIES = 16384
SERVERS = ("nginx", "redis")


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


def check_index(raw, pin):
    index = json.loads(raw)
    require(
        index["schemaVersion"] == 2 and index["mediaType"] == OCI + "index.v1+json",
        "index type",
    )
    candidates = [
        d
        for d in index["manifests"]
        if d.get("platform") == {"os": "linux", "architecture": "amd64"}
    ]
    require(len(candidates) == 1, "ambiguous or missing platform")
    desc = candidates[0]
    require(
        desc["digest"] == "sha256:" + pin["manifest"]
        and desc["size"] == pin["size"]
        and desc["mediaType"] == OCI + "manifest.v1+json",
        "tag changed",
    )


MANIFEST = OCI + "manifest.v1+json"
INDEX = OCI + "index.v1+json"
DOCKER = {
    "manifest.v1+json": "application/vnd.docker.distribution.manifest.v2+json",
    "config.v1+json": "application/vnd.docker.container.image.v1+json",
    "layer.v1.tar+gzip": "application/vnd.docker.image.rootfs.diff.tar.gzip",
}
LIST = "application/vnd.docker.distribution.manifest.list.v2+json"


def select(raw, expected=None):
    doc = json.loads(raw)
    require(doc["schemaVersion"] == 2, "unsupported registry schema")
    if doc["mediaType"] in (INDEX, LIST):
        require(expected is None, "platform manifest required")
        matches = [
            d
            for d in doc["manifests"]
            if d.get("platform") == {"os": "linux", "architecture": "amd64"}
        ]
        require(len(matches) == 1, "ambiguous or missing platform")
        desc = matches[0]
    else:
        desc = {
            "mediaType": doc["mediaType"],
            "digest": "sha256:" + digest(raw),
            "size": len(raw),
        }
    require(
        desc["mediaType"] in (MANIFEST, DOCKER["manifest.v1+json"])
        and re.fullmatch("sha256:[0-9a-f]{64}", desc["digest"])
        and 0 < desc["size"] <= 65536
        and (expected is None or desc["digest"] == expected),
        "invalid platform descriptor",
    )
    return {
        "manifest": desc["digest"][7:],
        "size": desc["size"],
        "media": desc["mediaType"],
    }


def pinned_ref(name):
    return "@sha256:" in name


def bearer_header(stream):
    raw = stream.read(4098).removesuffix(b"\n")
    require(
        1 <= len(raw) <= 4096 and re.fullmatch(rb"[A-Za-z0-9._~+/-]+=*", raw),
        "invalid registry credential",
    )
    return "Bearer " + raw.decode("ascii")


def source(name, cache, resolve=False, admission=None, *, public=None):
    hub = admission["hub"] if resolve and admission else None
    if hub:
        require(
            re.fullmatch(r"[a-z0-9-]{1,64}", hub["repository"])
            and re.fullmatch(r"[a-z0-9.-]{1,128}", hub["tag"]),
            "invalid registry name",
        )
    repo = "library/" + (hub["repository"] if hub else name)
    delegated = os.environ.get("SKIFFLET_CLOUD_WORKER") == "1"
    if delegated:
        require(public is not None and not cache and not resolve, "delegated mode")
        host, _, image = name.partition("/")
        policy = json.loads(Path(__file__).with_name("hub.json").read_bytes())
        require(
            name.partition("@")[0] in policy["repositories"]
            and re.fullmatch(r"[a-z0-9.-]+", host)
            and re.fullmatch(r"[a-z0-9_-]+(?:/[a-z0-9_-]+)*@sha256:[0-9a-f]{64}", image),
            "invalid delegated image",
        )
        repo, _, pinned = image.partition("@")
        tag = None
    elif public is not None:
        match = re.fullmatch(
            r"([a-z0-9][a-z0-9_-]*/[a-z0-9][a-z0-9._-]*)(?::([A-Za-z0-9_][A-Za-z0-9_.-]{0,127})|@(sha256:[0-9a-f]{64}))",
            name,
        )
        require(
            match is not None
            and len(name) <= 400
            and not resolve
            and (not cache or pinned_ref(name)),
            "invalid public reference",
        )
        repo, tag, pinned = match.groups()
    token = None
    authorization = None
    if "SKIFFLET_REGISTRY_AUTH" in os.environ:
        require(delegated and os.environ["SKIFFLET_REGISTRY_AUTH"] == "bearer", "registry mode")
        with os.fdopen(0, "rb") as stream:
            authorization = bearer_header(stream)

    def registry(path, limit):
        import http.client
        import ssl

        context = ssl.create_default_context(cafile=str(Path(__file__).with_name("registry.pem")))
        connection = http.client.HTTPSConnection(host, context=context, timeout=8)
        try:
            if authorization is None:
                connection.request("GET", "/v2/" + repo + path)
            else:
                connection.request("GET", "/v2/" + repo + path,
                                   headers={"Authorization": authorization})
            response = connection.getresponse()
            require(response.status == 200, "registry refused")
            data = response.read(limit + 1)
            require(len(data) <= limit, "registry response limit")
            return data
        finally:
            connection.close()

    def auth():
        nonlocal token
        if token is None:
            url = "https://auth.docker.io/token?service=registry.docker.io&scope="
            token = json.loads(get(url + "repository:" + repo + ":pull", {}, 16384))[
                "token"
            ]
        return "Bearer " + token

    if public is not None:
        if delegated:
            raw = registry("/manifests/" + pinned, 65536)
        elif cache:
            require(pinned is not None, "offline digest required")
            with (cache / pinned[7:]).open("rb") as stream:
                raw = stream.read(262145)
            require(
                len(raw) <= 262144 and digest(raw) == pinned[7:],
                "offline manifest mismatch",
            )
        else:
            raw = get(
                "https://registry-1.docker.io/v2/"
                + repo
                + "/manifests/"
                + (tag or pinned),
                {
                    "Authorization": auth(),
                    "Accept": ", ".join(
                        [INDEX, LIST, MANIFEST, DOCKER["manifest.v1+json"]]
                    ),
                },
                262144,
            )
        selected = select(raw, pinned)
        reviewed = os.environ.get("SKIFFLET_EXPECTED_MANIFEST")
        require(
            reviewed is None or reviewed == "sha256:" + selected["manifest"],
            "platform digest differs from the reviewed binding",
        )
        public.update(selected, response=raw.decode("utf-8"), source=name)
    if resolve:
        require(cache is None, "tag refresh requires registry access")
        pin = admission or PINS[name]
        raw = get(
            "https://registry-1.docker.io/v2/"
            + repo
            + "/manifests/"
            + (hub or pin)["tag"],
            {"Authorization": auth(), "Accept": OCI + "index.v1+json"},
            262144,
        )
        check_index(raw, pin)
        with Path("index.json").open("xb") as out:
            out.write(raw)

    def read(desc, kind):
        if kind == "config.v1+json":
            require(0 < desc["size"] <= 65536, "config budget")
        limit = (
            APP_PACKED if public is not None else (21 if name in SERVERS else 5) << 20
        )
        key = desc["digest"].removeprefix("sha256:")
        require(
            (
                desc["mediaType"] == OCI + kind
                or (public is not None and desc["mediaType"] == DOCKER[kind])
            )
            and len(key) == 64
            and all(c in "0123456789abcdef" for c in key)
            and desc["digest"] == "sha256:" + key
            and type(desc["size"]) is int
            and 0 < desc["size"] <= limit,
            "unexpected descriptor",
        )
        if (
            public is not None
            and kind == "manifest.v1+json"
            and digest(public["response"].encode()) == key
        ):
            data = public["response"].encode()
        elif delegated:
            data = registry("/blobs/" + desc["digest"], desc["size"])
        elif cache:
            with (cache / key).open("rb") as f:
                data = f.read(desc["size"] + 1)
        else:
            blob = kind != "manifest.v1+json"
            url = (
                "https://registry-1.docker.io/v2/"
                + repo
                + ("/blobs/" if blob else "/manifests/")
            )
            data = get(
                url + desc["digest"],
                {"Authorization": auth(), "Accept": desc["mediaType"]},
                desc["size"],
                blob,
            )
        require(
            len(data) == desc["size"] and digest(data) == key, "descriptor mismatch"
        )
        return data

    return read


def generic(name):
    return name.startswith("oci@sha256:")


def image(name, pin, read):
    manifest = json.loads(
        read(
            {
                "mediaType": pin.get("media", MANIFEST),
                "digest": "sha256:" + pin["manifest"],
                "size": pin["size"],
            },
            "manifest.v1+json",
        )
    )
    require(
        manifest["schemaVersion"] == 2
        and manifest["mediaType"] == pin.get("media", MANIFEST),
        "manifest",
    )
    config = json.loads(read(manifest["config"], "config.v1+json"))
    require((config["os"], config["architecture"]) == ("linux", "amd64"), "platform")
    if name in SERVERS:
        return server_files(name, manifest["layers"], config["rootfs"], read)
    defaults = {
        "Cmd": ["/hello" if name == "hello-world" else "/bin/sh"],
        "WorkingDir": "/",
        "Env": ["PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"],
    }
    if name == "bash":
        defaults.update(Entrypoint=["docker-entrypoint.sh"], Cmd=["bash"])
        defaults["Env"].extend(
            ["_BASH_VERSION=5.3.20", "_BASH_BASELINE=5.3", "_BASH_LATEST_PATCH=20"]
        )
    if generic(name):
        require(
            name == "oci@sha256:" + pin["manifest"]
            and isinstance(config["config"], dict),
            "OCI config",
        )
    else:
        require(config["config"] == defaults, "image defaults")
    layers = manifest["layers"]
    public = "media" in pin and generic(name)
    require(
        1 <= len(layers) <= (16 if public else 4)
        and all(type(d["size"]) is int and d["size"] > 0 for d in layers)
        and sum(d["size"] for d in layers) <= (APP_PACKED if public else 10 << 20),
        "layer budget",
    )
    remaining = APP_EXPANDED if public else MAX_BYTES
    archives = []
    for layer in layers:
        packed = read(layer, "layer.v1.tar+gzip")
        with gzip.GzipFile(fileobj=io.BytesIO(packed)) as stream:
            archive = stream.read(remaining + 1)
        remaining -= len(archive)
        require(remaining >= 0, "expanded budget")
        archives.append(archive)
    require(
        config["rootfs"]
        == {"type": "layers", "diff_ids": ["sha256:" + digest(a) for a in archives]},
        "diff ID",
    )
    return archives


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


def apply_layer(entries, data, remaining, *, final_aliases=False, application=False):
    # Work entirely in the virtual tree. No path from a tar is followed on disk.
    updates = {}
    seen = set()
    masks = []
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        for member in archive:
            path = PurePosixPath(member.name)
            if application:
                # tarfile has already applied these two fields. Validate the
                # resulting names and never materialize archive ownership.
                require(
                    set(member.pax_headers) <= {"path", "linkpath"},
                    "unsupported PAX metadata",
                )
                member.pax_headers = {}
                if member.isdir():
                    member.mode &= ~0o2000
            if (
                (application or final_aliases)
                and member.name in (".", "./")
                and member.isdir()
            ):
                continue
            # Some static multicall archives use hundreds of hard links.
            # Normalize only final-layer aliases of an earlier regular file
            # in the same layer. Never ask the host to resolve a tar link.
            copy_from = None
            if (application or final_aliases) and member.islnk():
                target = PurePosixPath(member.linkname)
                require(
                    target in updates
                    and updates[target][0].isfile()
                    and member.size == 0
                    and not member.mode & 0o6000,
                    "unsupported hard link",
                )
                if application and not final_aliases:
                    # Keep the bytes even if a later layer deletes the target.
                    # Charge each materialized copy against the root budget.
                    copy_from = updates[target]
                    member.type = tarfile.REGTYPE
                    member.mode = copy_from[0].mode
                else:
                    member.type = tarfile.SYMTYPE
                    member.linkname = "/" + str(target)
            require(
                0 < len(path.parts) <= 32
                and not path.is_absolute()
                and ".." not in path.parts
                and path not in seen
                and len(seen) < remaining
                and "\n" not in member.name
                and all(not part.startswith(".wh.") for part in path.parts[:-1]),
                "unsupported path",
            )
            seen.add(path)
            require(
                member.type in (tarfile.REGTYPE, tarfile.DIRTYPE, tarfile.SYMTYPE)
                and not member.mode & 0o6000
                and not member.pax_headers
                and 0 <= member.size <= len(data),
                "unsupported metadata",
            )
            if path.name.startswith(".wh."):
                target = path.name[4:]
                require(
                    member.isfile()
                    and not member.size
                    and target not in ("", ".", ".."),
                    "invalid whiteout",
                )
                opaque = target == ".wh..opq"
                require(opaque or not target.startswith(".wh."), "reserved whiteout")
                masks.append((path.parent if opaque else path.parent / target, opaque))
            else:
                payload = None
                if copy_from is not None:
                    payload = copy_from[1]
                elif member.isfile():
                    payload = archive.extractfile(member).read()
                elif member.issym():
                    payload = link_target(path, member.linkname)
                updates[path] = (member, payload)

    def prune(target, children_only):
        for key in list(entries):
            if (key == target and not children_only) or target in key.parents:
                del entries[key]

    # Whiteouts hide inherited entries only, regardless of their archive order.
    for target, opaque in masks:
        prune(target, opaque)
    for path, item in sorted(updates.items()):
        if path in entries and not item[0].isdir():
            prune(path, True)
        entries[path] = item
    for path in seen:
        for parent in list(path.parents)[:-1]:
            require(parent in entries and entries[parent][0].isdir(), "unsafe parent")
    return remaining - len(seen)


def server_files(name, layers, filesystem, read):
    # The reviewed images require neither entrypoint scripts nor the shell.
    # Only these regular files may materialize. Map SONAMEs explicitly so
    # extraction never follows an archive link, including links across layers.
    selected = {
        "lib/ld-musl-x86_64.so.1": "lib/ld-musl-x86_64.so.1",
        "usr/lib/libcrypto.so.3": "usr/lib/libcrypto.so.3",
        "usr/lib/libssl.so.3": "usr/lib/libssl.so.3",
    }
    if name == "nginx":
        selected.update(
            {
                "usr/sbin/nginx": "usr/sbin/nginx",
                "usr/lib/libpcre2-8.so.0.16.1": "usr/lib/libpcre2-8.so.0",
                "usr/lib/libz.so.1.3.2": "usr/lib/libz.so.1",
            }
        )
    else:
        selected["usr/local/bin/redis-server"] = "usr/local/bin/redis-server"
    require(
        1 <= len(layers) <= 8 and sum(l["size"] for l in layers) <= 32 << 20,
        "server layer budget",
    )
    require(
        filesystem["type"] == "layers" and len(filesystem["diff_ids"]) == len(layers),
        "server diff IDs",
    )
    files = {}
    remaining = 72 << 20
    for desc, expected in zip(layers, filesystem["diff_ids"], strict=True):
        packed = read(desc, "layer.v1.tar+gzip")
        h = hashlib.sha256()
        with tempfile.TemporaryFile(dir=".") as buf:
            with gzip.GzipFile(fileobj=io.BytesIO(packed)) as stream:
                while chunk := stream.read(1 << 20):
                    remaining -= len(chunk)
                    require(remaining >= 0, "server expanded budget")
                    h.update(chunk)
                    buf.write(chunk)
            require("sha256:" + h.hexdigest() == expected, "server diff ID")
            buf.seek(0)
            with tarfile.open(fileobj=buf, mode="r:") as archive:
                for index, m in enumerate(archive):
                    require(
                        index < 8192
                        and not any(
                            x.startswith(".wh.") for x in PurePosixPath(m.name).parts
                        ),
                        "server layer shape",
                    )
                    if m.name in selected:
                        require(
                            m.isfile()
                            and 0 < m.size <= 18 << 20
                            and not m.mode & 0o6000,
                            "server metadata",
                        )
                        files[selected[m.name]] = archive.extractfile(m).read()
    require(set(files) == set(selected.values()), "incomplete runtime")
    return files


def unpack(archives, root, *, oci=False, application=False, readonly_aliases=False):
    if isinstance(archives, dict):
        for mount in ("dev", "proc", "tmp"):
            (root / mount).mkdir()
        for path, content in archives.items():
            dest = root / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as f:
                f.write(content)
            dest.chmod(0o555)
        for folder in [*root.rglob("*"), root]:
            if folder.is_dir():
                folder.chmod(0o555)
        return
    entries = {}
    remaining = APP_ENTRIES if application else 1024
    for index, data in enumerate(archives):
        remaining = apply_layer(
            entries,
            data,
            remaining,
            application=application,
            final_aliases=oci
            and (not application or readonly_aliases)
            and index + 1 == len(archives),
        )
    if application:
        require(
            sum(len(payload) for m, payload in entries.values() if m.isfile())
            <= APP_EXPANDED,
            "materialized root budget",
        )
        require(
            len(set(entries) | {PurePosixPath(m) for m in ("dev", "proc", "tmp")})
            <= APP_ENTRIES,
            "root entries",
        )
    for mount in ("dev", "proc", "tmp"):
        key = PurePosixPath(mount)
        require(key not in entries or entries[key][0].isdir(), "mountpoint")
        (root / mount).mkdir()
    for path, (member, payload) in sorted(entries.items()):
        dest = root / path
        if member.isdir():
            dest.mkdir(exist_ok=True)
        elif member.isfile():
            with dest.open("xb") as out:
                out.write(payload)
            dest.chmod(member.mode & 0o555)
    for path, (member, payload) in entries.items():
        if member.issym():
            (root / path).symlink_to(payload)
    for path, (member, _) in sorted(entries.items(), reverse=True):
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


def worker(name, offline, mode):
    require(
        os.getuid() == os.geteuid() == 65531
        and os.getgid() == 65531
        and not os.getgroups(),
        "worker credentials",
    )
    if mode == "public":
        pin = {}
        read = source(name, offline, public=pin)
        name = "oci@sha256:" + pin["manifest"]
    elif generic(name):
        policy = json.loads(Path(__file__).with_name("oci.json").read_bytes())
        pin = policy[name]
        require(
            (offline is not None and mode == "pin")
            or (offline is None and mode in ("tag", "refresh") and pin.get("hub")),
            "invalid import mode",
        )
    else:
        pin = PINS[name]
    if mode != "public":
        read = source(
            name, offline, mode in ("tag", "refresh"), pin if generic(name) else None
        )
    if mode == "refresh":
        return

    def save(desc, kind):
        data = read(desc, kind)
        with Path(desc["digest"][7:]).open("xb") as blob:
            blob.write(data)
        return data

    archive = image(name, pin, save)
    root = Path("rootfs")
    root.mkdir()
    unpack(
        archive,
        root,
        oci=generic(name),
        application=mode == "public",
        readonly_aliases=os.environ.get("SKIFFLET_READONLY_ALIASES") == "1",
    )
    if mode == "public":
        with Path("index.json").open("x") as out:
            json.dump(
                {
                    "source": pin["source"],
                    "response": pin["response"],
                    "tree": tree(root),
                },
                out,
                ensure_ascii=False,
            )
    else:
        require(tree(root) == pin["tree"], "normalized root mismatch")


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("output", nargs="?", type=Path)
    args.add_argument("--worker")
    args.add_argument(
        "--mode", choices=("pin", "tag", "refresh", "public"), default="pin"
    )
    args.add_argument("--offline", type=Path, help="read blobs named by bare SHA-256")
    options = args.parse_args()
    if options.worker:
        return worker(options.worker, options.offline, options.mode)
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
