"""Guest-only, single-layer command profiles. No caller-supplied runtime options."""
import base64
import gzip
import io
import json
import os
from pathlib import Path
import signal
import tarfile

from hub import blob, check, digest

HERE = Path(__file__).parent
POLICY = json.loads((HERE / "command-policy.json").read_text())
SEARCH = POLICY["env"][0].removeprefix("PATH=").split(":")
LIMIT = 32768
PROFILES = {item["name"]: item for item in json.loads((HERE / "images.json").read_text())}
BINARY = {
    "alpine": "9f13dddddf82f22c0c3083dba22cf37d40838323dc29c65f92e475431c4f73c0",
    "busybox": "15724c3b3db1d66291db9d5b81ba18327e549a9bb84f6f58f788764ec918828e",
}


def layer(name, data):
    profile = PROFILES[name]
    objects = []
    offset = 0
    for key in ("manifest", "config", "layer"):
        part = profile[key]
        end = offset + part["size"]
        value = data[offset:end]
        check(len(value) == part["size"] and digest(value) == part["sha256"], "image drift")
        objects.append(value)
        offset = end
    check(len(data) == offset, "trailing image data")
    manifest = json.loads(objects[0])
    check(manifest["schemaVersion"] == 2 and manifest["mediaType"] ==
          "application/vnd.oci.image.manifest.v1+json", "manifest type")
    config = json.loads(blob(manifest["config"], "config.v1+json", objects[1]))
    check((config["os"], config["architecture"], config["variant"]) == ("linux", "arm64", "v8"), "platform")
    expected = {"Cmd": ["sh"], "Env": POLICY["env"][:1]}
    if name == "alpine":
        expected.update(Cmd=["/bin/sh"], WorkingDir="/")
    check(config["config"] == expected, "image configuration")
    descriptor, = manifest["layers"]
    compressed = blob(descriptor, "layer.v1.tar+gzip", objects[2])
    limit = 12 * 1024 * 1024
    with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
        raw = stream.read(limit + 1)
    check(len(raw) <= limit and config["rootfs"] ==
          {"type": "layers", "diff_ids": ["sha256:" + digest(raw)]}, "layer diff ID")
    return raw


def inventory(archive):
    entries = {}
    for entry in archive:
        name = entry.name
        check(name not in entries and len(entries) < 1024, "duplicate or excessive members")
        if name == "." and entry.isdir():
            entries[name] = entry
            continue
        check(all(p not in ("", ".", "..") and not p.startswith(".wh.") for p in name.split("/")),
              "unsafe member name")
        check(entry.type in (tarfile.REGTYPE, tarfile.DIRTYPE, tarfile.SYMTYPE, tarfile.LNKTYPE)
              and not entry.mode & 0o6000 and not entry.sparse, "unsupported member")
        check(name.split("/")[0] not in ("tmp", "dev", "proc") or
              (entry.isdir() and "/" not in name), "nonempty mount point")
        entries[name] = entry
    for name, entry in entries.items():
        parent = name.rpartition("/")[0]
        if parent:
            check(parent in entries and entries[parent].isdir(), "missing or linked parent")
        if entry.islnk():
            check(entry.linkname in entries and entries[entry.linkname].isreg(), "invalid hard link")
        if entry.issym():
            # Absolute links are interpreted inside the eventual container root.
            depth = 0 if entry.linkname.startswith("/") else name.count("/")
            for part in entry.linkname.split("/"):
                if part not in ("", "."):
                    depth += -1 if part == ".." else 1
                    check(depth >= 0, "symlink escapes root")
    return entries


def unpack(raw, root):
    with tarfile.open(mode="r:", fileobj=io.BytesIO(raw)) as archive:
        entries = inventory(archive)
        root.mkdir(parents=True)
        for name in sorted(entries):
            if entries[name].isdir() and name != ".":
                (root / name).mkdir()
        for name, entry in entries.items():
            if entry.isreg():
                path = root / name
                with path.open("xb") as f:
                    f.write(archive.extractfile(entry).read())
                path.chmod(entry.mode & 0o555)
        for name, entry in entries.items():
            if entry.islnk():
                os.link(root / entry.linkname, root / name, follow_symlinks=False)
        for name in ("tmp", "dev", "proc"):
            (root / name).mkdir(exist_ok=True)
            (root / name).chmod(0o555)
        for name, entry in entries.items():
            if entry.issym():
                (root / name).symlink_to(entry.linkname)
        # Every directory and its ancestors were checked before creating any link.
        for name, entry in entries.items():
            if entry.isdir():
                (root / name).chmod(entry.mode & 0o555)
        root.chmod(0o555)


def arguments(data):
    check(len(data) <= 16384, "oversized request")
    args = json.loads(data)
    check(type(args) is list and 1 <= len(args) <= 64 and
          all(type(s) is str and "\0" not in s for s in args), "invalid arguments")
    name = args[0]
    check(name and ("/" not in name or name.rpartition("/")[0] in SEARCH)
          and name.split("/")[-1] not in ("", ".", ".."), "unsupported command path")
    return args


def outcome(status):
    result, kind, value = status
    if result == "timeout":
        return "timeout", 124
    if result == "signal" and kind == "killed":
        number = signal.Signals["SIG" + value].value
        return "signal", 128 + number
    check(kind == "exited" and value.isdecimal() and 0 <= int(value) <= 255 and
          result == ("success" if value == "0" else "exit-code"), "invalid process result")
    return "exit", int(value)


class MissingCommand(Exception):
    pass


class CommandImage:
    def __init__(self, name, data, request, console=None):
        self.name = name
        self.console = console
        self.args = arguments(request)
        if console:
            check(name == "alpine" and self.args == ["sh"], "unsupported terminal")
        self.raw = layer(name, data)
        with tarfile.open(mode="r:", fileobj=io.BytesIO(self.raw)) as archive:
            entries = inventory(archive)
        command = self.args[0]
        candidates = [command] if command.startswith("/") else [f"{d}/{command}" for d in SEARCH]
        for candidate in candidates:
            entry = entries.get(candidate[1:])
            if entry and not entry.isdir() and entry.mode & 0o001:
                self.args[0] = candidate
                break
        else:
            raise MissingCommand()
        self.output = None

    def prepare(self, path, token, profile, template):
        check(digest(template.read_bytes()) == profile["template"], "template drift")
        root = path / "bundle/rootfs"
        unpack(self.raw, root)
        check(not (root / "bin").is_symlink() and not (root / "bin/busybox").is_symlink() and
              digest((root / "bin/busybox").read_bytes()) == profile["fixture"] == BINARY[self.name],
              "unexpected image binary")
        spec = json.loads(template.read_text().replace("@ID@", token))
        process = spec["process"]
        process.update(args=self.args, env=POLICY["env"])
        process["rlimits"].extend(POLICY["rlimits"])
        spec["linux"]["seccomp"]["syscalls"].extend(POLICY["syscalls"])
        # Youki applies nodev to readonlyPaths. Keep the private directory
        # non-writable while permitting only the three reviewed devices.
        dev, = (m for m in spec["mounts"] if m["destination"] == "/dev")
        dev["options"] = ["nosuid", "noexec", "mode=555", "size=1m"]
        spec["linux"]["readonlyPaths"].remove("/dev")
        if self.console:
            shell = POLICY["shell"]
            profile_env = shell["env"]
            if self.console.mirror:
                net = POLICY["alpineNetwork"]
                spec["root"]["readonly"] = False
                process["user"] = net["user"]
                process["rlimits"][-1] = net["limit"]
                for node in spec["linux"]["devices"]:
                    node["uid"] = 65534
                spec["linux"]["seccomp"]["syscalls"].extend(net["rules"])
                profile_env = net["env"]
                self.console.mirror.prepare(root)
            process.update(terminal=True, env=process["env"] + profile_env)
            spec["mounts"].append(shell["mount"])
            spec["linux"]["seccomp"]["syscalls"].append(shell["rule"])
            self.console.listen(path)
        config = root.parent / "config.json"
        config.write_text(json.dumps(spec))
        config.chmod(0o444)
        root.parent.chmod(0o555)
        (path / "runtime").mkdir()
        return digest(config.read_bytes())

    def collect(self, path, status):
        reason, code = outcome(status)
        if self.console:
            if self.console.overflow:
                reason, code = "overflow", 125
            self.output = f"{reason} {code} {self.console.sent}"
            return ["terminal"]
        streams = []
        for name in ("stdout", "stderr"):
            with (path / name).open("rb") as f:
                data = f.read(LIMIT + 1)
            if len(data) > LIMIT:
                reason, code = "overflow", 125
            streams.append(base64.b64encode(data[:LIMIT]).decode("ascii") or "-")
        self.output = f"{self.name} {reason} {code} " + " ".join(streams)
        return streams
