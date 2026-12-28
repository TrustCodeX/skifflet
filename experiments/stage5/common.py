"""Trusted, fixed-profile helpers for a disposable stage 5 guest only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path("/opt/s5")
S1 = Path("/opt/skifflet-stage1")
sys.path.insert(0, str(S1))
import run as original

CG = Path("/sys/fs/cgroup")
DB = Path("/var/lib/s5")
BIN = ROOT / "docker/usr/bin"
ENV = f"{BIN}:{BIN.parent}/sbin:/usr/sbin:/usr/bin:/sbin:/bin"
os.environ["PATH"] = ENV
boot = original.BOOT
check = original.check
cmd = original.command
digest = original.digest
clock = time.monotonic_ns


def wait(fn, what, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = fn()
        if value:
            return value
        time.sleep(.005)
    raise RuntimeError("timeout waiting for " + what)


def manager(unit):
    return int(cmd("systemctl", "show", "--value", "-p", "MainPID", unit))


def service(unit, *args):
    cmd("systemd-run", "--quiet", "--collect", "--service-type=exec", "--unit", unit,
        "-p", "Restart=no", "-p", "Delegate=yes", "-p", "TimeoutStopSec=25",
        "-p", "RuntimeMaxSec=1200", "-p", "LimitCORE=0", "-E", f"PATH={ENV}", *args)


def live(pid, engine):
    root = Path(f"/proc/{pid}")
    status = {k: v.split() for k, v in (line.split(":", 1) for line in
                                       (root / "status").read_text().splitlines())}
    check(status["NSpid"] == [str(pid), "1"], "not namespace init")
    check(all(status[k] == ["65532"] * 4 for k in ("Uid", "Gid")) and status["Groups"] == (["65532"] if engine == "docker" else []), "wrong user")
    check(all(int(status["Cap" + k][0], 16) == 0 for k in ("Inh", "Prm", "Eff", "Bnd", "Amb")), "capabilities")
    check(status["NoNewPrivs"] == ["1"] and status["Seccomp"] == ["2"], "unconfined")
    check(int(status["Seccomp_filters"][0]) >= 2, "missing fixture filter")
    check(int(status["SigCgt"][0], 16) & (1 << 14), "no stop handler")
    for ns in ("pid", "net", "mnt", "ipc", "uts", "cgroup"):
        check(not (root / "ns" / ns).samefile(f"/proc/1/ns/{ns}"), "shared " + ns)
    check(set(p.name for p in (root / "fd").iterdir()) == set("012"), "leaked descriptors")
    check(set(line.split(":")[0].strip() for line in (root / "net/dev").read_text().splitlines()[2:]) <= {"lo"},
          "network interface")
    mounts = [line.split() for line in (root / "mountinfo").read_text().splitlines()]
    flags = {line[4]: set(line[5].split(",")) for line in mounts}
    check("ro" in flags["/"] and {"nodev", "nosuid", "noexec"} <= flags["/tmp"], "mounts")
    check(any(line[4] == "/tmp" and "size=8192k" in line[-1] for line in mounts), "scratch size")
    check(digest(root / "exe") == digest(original.PAYLOAD), "wrong fixture")
    leaf = CG / (root / "cgroup").read_text().strip().removeprefix("0::/")
    check(CG in leaf.parents and (leaf / "cgroup.procs").read_text().split() == [str(pid)], "cgroup")
    for key, limit in original.LIMITS.items():
        check((leaf / key).read_text().strip() == limit, (engine, key, leaf))
    if engine == "skifflet":
        check(status["PPid"] == ["1"], "wrong parent")
    return leaf


def journal(match, start, bound):
    text = cmd("journalctl", "-b", "--no-pager", "-o", "cat", match)
    marks = [line for line in text.splitlines() if line.startswith("s5 ")]
    check(len(marks) == 2, ("unexpected markers", marks))
    ready = int(marks[0].split()[-1])
    check(sorted(marks) == [f"s5 check {ready:020}", f"s5 ready {ready:020}"], marks)
    check(start <= ready <= bound, "ready timestamp outside launch")
    return (ready - start) // 1000
