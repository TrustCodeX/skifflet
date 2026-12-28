"""One fixed ARM64 session. Only the observer writes protocol records."""
import grp
import json
import os
from pathlib import Path
import platform
import pwd
import sys
import uuid

HERE = Path("/opt/skifflet-stage1")
sys.path.insert(0, str(HERE))
import audit
import commands
import egress
import hub
import shell
import run as s1


def preflight():
    check = s1.check
    check(os.getuid() == 0 and platform.machine() == "aarch64", "expected ARM64 Linux")
    check("skifflet.guest=arm64" in Path("/proc/cmdline").read_text().split(), "guest boot")
    check(Path("/proc/1/comm").read_text().strip() == "systemd", "manager")
    check(platform.release().startswith("6.12.") and Path("/etc/debian_version").read_text().startswith("13."), "kernel")
    check(s1.command("systemctl", "--version").startswith("systemd 257 "), "manager version")
    check(s1.command("systemctl", "is-active", "systemd-journald") == "active", "journal")
    failed = s1.command("systemctl", "--failed", "--no-legend", "--plain")
    check(not failed, failed)
    check(s1.command("stat", "-fc", "%T", "/sys/fs/cgroup") == "cgroup2fs", "hierarchy")
    controllers = Path("/sys/fs/cgroup/cgroup.controllers").read_text().split()
    check({"cpu", "memory", "pids"} <= set(controllers), "controllers")
    check(os.listdir("/sys/class/net") == ["lo"], "unexpected network")
    filesystems = {row.split()[2] for row in Path("/proc/mounts").read_text().splitlines()}
    check(not filesystems & {"virtiofs", "9p", "nfs", "nfs4", "cifs"}, "unexpected share")
    check(s1.command("stat", "-fc", "%T", "/") == "tmpfs", "unexpected persistent root")
    for lookup in (pwd.getpwuid, grp.getgrgid):
        try:
            lookup(65532)
        except KeyError:
            continue
        raise RuntimeError("fixture identity already in use")
    hashes = json.loads((HERE / "inputs.json").read_text())
    inputs = (s1.BIN, s1.PAYLOAD, s1.TEMPLATE, HERE / "run.py", HERE / "audit.py", HERE / "guest.py",
              HERE / "hub.py", HERE / "commands.py", HERE / "shell.py", HERE / "command-policy.json",
              HERE / "images.json", HERE / "egress.py")
    check(set(hashes) == {f.name for f in inputs}, "input set")
    for f in inputs:
        check(not f.is_symlink() and f.is_file() and s1.digest(f) == hashes[f.name], "input drift")
        check(f.stat().st_uid == 0 and not f.stat().st_mode & 0o222, "unsafe input")
    policy = json.loads(s1.TEMPLATE.read_text())["linux"]["seccomp"]
    check(policy["architectures"] == ["SCMP_ARCH_AARCH64"] and
          policy["defaultAction"] == "SCMP_ACT_ERRNO", "unexpected policy")
    return dict(boot=s1.BOOT, template=hashes[s1.TEMPLATE.name],
                fixture=hashes[s1.PAYLOAD.name], binary=hashes[s1.BIN.name])


def emit(record):
    with open("/dev/hvc0", "w") as port:
        print("\nSKIFFLET/1 " + record, file=port, flush=True)


def main():
    os.umask(0o077)
    profile = preflight()
    s1.BASE.mkdir(mode=0o700)
    run = uuid.uuid4().hex
    managers, instances = set(), set()
    emit("READY arm64 systemd cgroup2")
    images = [arg.split("=", 1)[1] for arg in Path("/proc/cmdline").read_text().split()
              if arg.startswith("skifflet.image=")]
    s1.check(len(images) <= 1 and all(name in commands.PROFILES for name in images), "unexpected image")
    imported = bool(images)
    name = images[0] if imported else None
    interactive = "skifflet.tty=1" in Path("/proc/cmdline").read_text().split()
    s1.check(not interactive or name == "alpine", "unexpected terminal")
    networks = [x for x in Path("/proc/cmdline").read_text().split() if x.startswith("skifflet.network=")]
    s1.check(not networks or (interactive and networks == ["skifflet.network=alpine"]), "unexpected network")
    image_file = HERE / "image.oci"
    request = HERE / "command.json"
    s1.check(imported == image_file.is_file(), "missing or unsolicited image")
    s1.check((name in commands.BINARY) == request.is_file(), "unexpected command")
    if imported:
        if name == "hello-world":
            image = hub.Image(image_file.read_bytes())
            binary = hub.EXECUTABLE
        else:
            try:
                console = shell.Console(emit, egress.Mirror() if networks else None) if interactive else None
                image = commands.CommandImage(name, image_file.read_bytes(), request.read_bytes(), console)
            except commands.MissingCommand:
                emit(f"MISSING {name}")
                cleanup(0)
                return
            binary = commands.BINARY[name]
        case = "alpine-net" if networks else "alpine-tty" if interactive else name
        result = s1.trial(case, run, dict(profile, fixture=binary), image=image)
        attempt, = s1.BASE.iterdir()
        child = (attempt / "created").read_text()
        s1.check(child == (attempt / "handoff").read_text() == (attempt / "start").read_text()
                 and audit.load(attempt / "intent")["run"] == run, "handoff drift")
        if name == "hello-world":
            s1.check(result["result"] == ("success", "exited", "0") and image.output, "image failed")
            emit("OUTPUT " + image.output)
            emit("PASS hello-world 0")
        else:
            emit(("EXIT " if interactive else "COMMAND ") + image.output)
    else:
        smoke(run, profile, managers, instances)
    cleanup(1 if imported else 3)


def smoke(run, profile, managers, instances):
    for case, code in (("exit0", 0), ("exit42", 42), ("term", 0)):
        result = s1.trial(case, run, profile)
        paths = [f for f in s1.BASE.glob("*/intent") if audit.load(f)["case"] == case]
        s1.check(len(paths) == 1, "wrong attempt count")
        intent = audit.load(paths[0])
        s1.check(intent["run"] == run, "wrong session")
        manager, verified = audit.inspect_trial(paths[0].parent, intent, profile)
        instance = intent["reserved_instance"]
        s1.check(manager not in managers and instance not in instances, "identity reuse")
        # The in-memory result is a tuple. JSON evidence uses an array.
        s1.check(dict(result, result=list(result["result"])) == verified
                 and result["result"][2] == str(code), "incorrect result")
        managers.add(manager)
        instances.add(instance)
        emit(f"PASS {case} {code} streams=2")


def cleanup(expected):
    s1.check(len(list(s1.BASE.iterdir())) == expected, "unexpected invocation")
    s1.check(not s1.command("systemctl", "list-units", "--all", "--no-legend", "skifflet-*.service"),
             "uncollected unit")
    s1.check(not list(Path("/sys/fs/cgroup").rglob("skifflet-*.service")), "orphan cgroup")
    s1.check(str(s1.BASE) not in Path("/proc/self/mountinfo").read_text(), "leftover mount")
    for proc in Path("/proc").glob("[0-9]*/comm"):
        try:
            s1.check(proc.read_text().strip() not in ("fixture", "hello", "skifflet-stage1"), "leftover process")
        except (FileNotFoundError, ProcessLookupError):
            pass
    emit(f"CLEAN {expected}")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        emit("FAIL")
        raise
