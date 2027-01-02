"""ADR 0098 guest-only checks. Never run against an installed node."""

import json
import os
import re
import stat
import subprocess
from pathlib import Path
from uuid import UUID

MIB = 1 << 20
OUTER = Path("/loop-lab")
BACKING = OUTER / "state.ext4"
INNER = Path("/trial")
STATE = Path("/var/lib/skifflet-v0380")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def output(*argv):
    return subprocess.check_output(argv, text=True, timeout=30).strip()


def private(path, mode):
    s = path.lstat()
    require(s.st_uid == s.st_gid == 0 and s.st_mode == mode, "owner or mode")
    return s


def check_file(path, device, size):
    s = private(path, stat.S_IFREG | 0o600)
    require(s.st_dev == device and s.st_nlink == 1, "backing identity")
    require(s.st_size == size and s.st_blocks * 512 >= size, "allocation")
    return s.st_ino


def verify_mount(path, uuid):
    require(os.path.ismount(path), "missing mount")
    device = Path("/dev/disk/by-uuid", uuid).stat()
    require(stat.S_ISBLK(device.st_mode) and device.st_rdev == path.stat().st_dev,
            "wrong device")
    require(device.st_rdev != Path("/").stat().st_dev, "root fallback")
    fs, flags = output("findmnt", "-nro", "FSTYPE,OPTIONS", "-M", path).split()
    opts = set(flags.split(","))
    require(fs == "ext4" and {"rw", "nodev", "nosuid"} <= opts, "mount flags")
    require(not opts.intersection({"noexec", "discard"}), "unexpected options")
    return device.st_rdev


def refused(label, fn):
    try:
        fn()
    except ValueError as e:
        require(str(e) == label, "unexpected preflight refusal")
        print("S98 refused", label, flush=True)
        return
    raise RuntimeError("unsafe mount accepted")


def pressure():
    def free():
        v = os.statvfs(INNER)
        return v.f_bavail * v.f_frsize

    before = free()
    amount = before - 1536 * MIB
    require(0 < amount <= 2560 * MIB, "pressure budget")
    path = INNER / "pressure"
    with path.open("xb") as f:
        try:
            os.posix_fallocate(f.fileno(), 0, amount)
            os.fsync(f.fileno())
            low = free()
            require(1408 * MIB <= low < 1664 * MIB, "pressure bounds")
        finally:
            path.unlink()
    os.sync()
    require(free() >= before - MIB, "space not reclaimed")
    print("S98 inner MiB", before // MIB, low // MIB, free() // MIB, flush=True)


def associated(loop):
    lines = output("losetup", "-j", BACKING).splitlines()
    return len(lines) == 1 and lines[0].split(":", 1)[0] == loop


def prepare():
    require(__debug__ and os.geteuid() == 0, "guest assertions required")
    cfg = json.loads(Path("loop.json").read_bytes())
    outer, inner = (str(UUID(cfg[k])) for k in ("outer", "inner"))
    require(outer != inner and Path("expectedfs").read_text().strip() == inner,
            "assignment")
    dev = verify_mount(OUTER, outer)
    private(OUTER, stat.S_IFDIR | 0o700)
    require(output("blockdev", "--getsize64", "/dev/disk/by-uuid/" + outer)
            == str(8192 * MIB), "outer size")
    require(not STATE.is_mount() and not any(STATE.iterdir()), "state in use")
    refused("missing mount", lambda: verify_mount(STATE, inner))
    size = 4096 * MIB
    seed = OUTER / "provision"
    record = OUTER / "identity"
    first = seed.exists()
    if first:
        require(seed.read_text().strip() == inner and not record.exists(), "seed")
        require(not Path("/dev/disk/by-uuid", inner).exists(), "already assigned")
        seed.rename(OUTER / "consumed")
        os.sync()
        with BACKING.open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            os.posix_fallocate(f.fileno(), 0, size)
            os.fsync(f.fileno())
        inode = check_file(BACKING, dev, size)
        output("mkfs.ext4", "-q", "-E", "nodiscard", "-U", inner, BACKING)
        with record.open("x") as f:
            f.write(str(inode))
        os.sync()
    require(check_file(BACKING, dev, size) == int(record.read_text()), "changed file")
    require(not output("losetup", "-j", BACKING), "already attached")
    loop = output("losetup", "--find", "--show", BACKING)
    require(re.fullmatch(r"/dev/loop[0-9]+", loop), "loop path")
    require(associated(loop),
            "ambiguous loop")
    require(output("blkid", "-p", "-s", "UUID", "-o", "value", loop) == inner,
            "wrong filesystem")
    output("udevadm", "settle", "--timeout=10")
    require(Path("/dev/disk/by-uuid", inner).samefile(loop), "loop UUID")
    output("mount", "--bind", OUTER, STATE)
    try:
        refused("wrong device", lambda: verify_mount(STATE, inner))
    finally:
        output("umount", STATE)
    INNER.mkdir(mode=0o700)
    output("mount", "-o", "nodev,nosuid", loop, INNER)
    require(verify_mount(INNER, inner) != dev, "shared device")
    run = Path("run").read_text().strip()
    require(re.fullmatch("[a-f0-9]{32}", run), "run identifier")
    trial = INNER / run
    if first:
        require(not trial.exists(), "unexpected state")
        pressure()
    else:
        private(trial, stat.S_IFDIR | 0o700)
        private(trial / "state", stat.S_IFDIR | 0o700)
        require((trial / "managed.json").is_file(), "missing checkpoint")
    print("S98 storage verified", first, flush=True)
    return first, loop, inner


def bound(ctx):
    first, loop, inner = ctx.loop_data
    require(first == ctx.initial, "unexpected initialization")
    verify_mount(STATE, inner)
    private(STATE, stat.S_IFDIR | 0o700)
    require(STATE.samefile(ctx.trial / "state"), "wrong bind")
    require(associated(loop),
            "loop association")


def isolation(ctx):
    bound(ctx)
    targets = [BACKING, Path(ctx.loop_data[1]), STATE / "ledger.db"]
    for path in targets:
        path.stat()
    for uid in (ctx.agent_uid, 65532):
        # Probe host DAC with no supplementary groups, outside the containers.
        subprocess.run(
            [ctx.sys.executable, "-I", "-c", """
import os, sys
for p in sys.argv[1:]:
    for mode in (os.O_RDONLY, os.O_WRONLY):
        try:
            fd = os.open(p, mode | os.O_NOFOLLOW)
        except PermissionError:
            continue
        os.close(fd)
        raise RuntimeError('unexpected access')
""", *targets],
            user=uid, group=ctx.agent_gid if uid == ctx.agent_uid else uid, extra_groups=[], timeout=5, check=True,
        )
    print("S98 agent and workload UID access denied", flush=True)
