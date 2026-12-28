"""One engine, one fresh guest. A pilot never emits benchmark samples."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import select
import shutil
import sys
import time
import uuid

sys.path.insert(0, "/opt/s5")
import analysis
import controller as ctl
import reference as docker
import sampling
from common import (BIN, CG, DB, ROOT, check, clock, cmd, digest, journal, live,
                    manager, original as s, service, wait)


class Engine:
    def __init__(self, name):
        self.name = name
        self.sk = name == "skifflet"
        self.unit = ctl.UNIT if self.sk else docker.DAEMON
        self.active = {}
        self.running = False

    def start(self):
        if self.sk:
            for path in (ctl.REQUEST, ctl.REPLY):
                os.mkfifo(path, 0o600)
            self.fds = [os.open(p, os.O_RDWR) for p in (ctl.REQUEST, ctl.REPLY)]
            service(self.unit, "/usr/bin/python3", "-I", "-B", ROOT / "controller.py")
            check(self.receive() == {}, "dirty controller")
        else:
            self.spec = docker.config(docker.start())
        self.running = True

    def receive(self):
        reply = bytearray()
        end = time.monotonic() + 25
        while not reply.endswith(b"\n"):
            ready = select.select([self.fds[1]], [], [], 1)[0]
            if ready:
                reply.extend(os.read(self.fds[1], 65536))
            else:
                check(manager(self.unit) > 0, "controller died")
            check(time.monotonic() < end and len(reply) <= 65536, "controller reply")
        return json.loads(reply)

    def request(self, action, token):
        os.write(self.fds[0], f"{action} {token}\n".encode())
        return self.receive()

    def restart(self):
        old = manager(self.unit)
        begin = clock()
        cmd("systemctl", "restart", self.unit)
        if self.sk:
            check(self.receive() == self.active, "identity changed on recovery")
        else:
            wait(docker.available, "live restore", 25)
            check(docker.listing() == set(self.active), "Docker recovery inventory")
        elapsed = (clock() - begin) // 1000
        check(old > 0 and manager(self.unit) not in (old, 0), "controller did not restart")
        return elapsed

    def launch(self, token):
        start = clock()
        if self.sk:
            binding = self.request("launch", token)
            pid = binding[0]
            match = "_SYSTEMD_INVOCATION_ID=" + binding[1]
        else:
            token = docker.launch(self.spec)
            pid = docker.inspect(token)
            binding = [pid]
            match = "CONTAINER_ID_FULL=" + token
        check(token not in self.active, "duplicate container")
        self.active[token] = binding
        fd = os.pidfd_open(pid)
        wait(lambda: int(next(line.split()[1] for line in Path(f"/proc/{pid}/status").read_text().splitlines()
                              if line.startswith("SigCgt:")), 16) & (1 << 14), "signal disposition")
        leaf = live(pid, self.name)
        check(leaf.parent.name == ctl.unit(token) if self.sk else leaf.name == f"docker-{token}.scope",
              "unexpected leaf")
        return dict(key=token, pid=pid, fd=fd, leaf=leaf, start=start, match=match,
                    identity=sampling.identity(sampling.PROC, pid))

    def verify(self, jobs):
        for j in jobs:
            pid = j["pid"]
            check(not select.select([j["fd"]], [], [], 0)[0], "original process exited")
            check(sampling.identity(sampling.PROC, pid) == j["identity"], "process moved")
            if self.sk:
                s.readback(ctl.unit(j["key"]), self.active[j["key"]][1], pid, "none", "active")
            else:
                check(docker.inspect(j["key"]) == pid, "replaced Docker process")
            check(live(pid, self.name) == j["leaf"], "lost isolation")

    def stop(self, job):
        key = job["key"]
        begin = clock()
        if self.sk:
            check(self.request("stop", key) == self.active[key], "unexpected stop")
        else:
            docker.stop(key, job["leaf"])
        elapsed = (clock() - begin) // 1000
        check(select.select([job["fd"]], [], [], 0)[0] and not job["leaf"].exists(), "incomplete release")
        os.close(job["fd"])
        del self.active[key]
        return elapsed

    def inventory(self):
        roles = {r: [] for r in analysis.ROLES}
        roles.update(systemd=[1], journal=[manager("systemd-journald.service")])
        names = {"dockerd": "controller", "containerd": "runtime", "containerd-shim-runc-v2": "shim",
                 "runc": "runtime", "skifflet-stage1": "runtime", "fixture": "workload"}
        for root in Path("/proc").iterdir():
            if not root.name.isdecimal():
                continue
            try:
                name = (root / "exe").readlink().name
                role = names.get(name)
                if name.startswith("python") and b"/opt/s5/controller.py" in (root / "cmdline").read_bytes().split(b"\0"):
                    role = "controller"
            except (FileNotFoundError, ProcessLookupError):
                continue
            if role:
                roles[role].append(int(root.name))
        expected = [manager(self.unit)] if self.running else []
        check(roles["controller"] == expected, ("controller inventory", roles))
        check(set(roles["workload"]) == {b[0] for b in self.active.values()}, "unexpected workload")
        reference = self.running and not self.sk
        check(roles["runtime"] == ([manager(docker.RUNTIME)] if reference else []), "runtime inventory")
        check(len(roles["shim"]) == (len(self.active) if reference else 0), "shim inventory")
        if reference:
            ids = set(self.active)
            for pid in roles["shim"]:
                argv = Path(f"/proc/{pid}/cmdline").read_bytes().decode().split("\0")
                ids.remove(argv[argv.index("-id") + 1])
            check(not ids, "missing shim")
        return roles

    def closed(self):
        check(not self.active, "live jobs")
        if self.running and not self.sk:
            check(not docker.api("/containers/json?all=true"), "leftover containers")
        check(not cmd("systemctl", "list-units", "--all", "--plain", "--no-legend",
                      "skifflet-*.service", "docker-*.scope"), "uncollected units")
        check(not list((CG / "skifflet.slice").glob("skifflet-*.service"))
              and not list((CG / "system.slice").glob("docker-*.scope")), "orphan cgroup")
        check(not any("/overlay2/" in line and "/merged " in line for line in
                      Path("/proc/self/mountinfo").read_text().splitlines()), "mount remains")
        self.inventory()


def window(engine, row, pilot):
    n = row["density"]
    phase = row["phase"]
    check(sampling.kib(Path("/proc/meminfo").read_text(), "MemAvailable") > 3 * 1024**2, "low memory")
    if phase == "idle":
        engine.start()
    tokens = [uuid.uuid4().hex for _ in range(n)]
    if engine.sk:
        for token in tokens:
            path = s.BASE / token
            path.mkdir(mode=0o700)
            s.prepare(path, "term", token, ctl.PROFILE)
    jobs = [engine.launch(token) for token in tokens]
    engine.verify(jobs)
    time.sleep(2 if pilot else 5)
    bound = clock()
    if pilot:
        processes = sampling.snapshot(sampling.PROC, engine.inventory())
        sampling.cgroup_memory(CG, processes)
    else:
        gauges, overhead = sampling.sample(engine.inventory)
        print("Observer", json.dumps(overhead), flush=True)
    recovery = None
    if phase != "clean":
        recovery = engine.restart()
        engine.verify(jobs)
    release = [engine.stop(job) for job in jobs]
    engine.closed()
    ready = []
    if jobs:
        cmd("journalctl", "--sync")
        ready = [journal(j["match"], j["start"], bound) for j in jobs]
    if not pilot:
        record = dict(row, **gauges, verified=True, ready_us=ready, release_us=release, recovery_us=recovery)
        check(record["elapsed_us"] < 63_000_000, "excessive clock drift")
        analysis.validate(record, row)
        print("Sample", json.dumps(record), flush=True)
    print("PASS", engine.name, phase, n, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=int, choices=range(10))
    parser.add_argument("manifest")
    parser.add_argument("--cpus", type=int, choices=(1, 2, 4), default=4)
    parser.add_argument("--pilot", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    os.chdir(ROOT)
    check(digest("trial.sha256") == args.manifest, "wrong manifest")
    cmd("sha256sum", "--quiet", "-c", "trial.sha256")
    lock = os.open(s.BASE, os.O_DIRECTORY)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    check(not any(s.BASE.iterdir()) and not Path("/var/lib/docker").exists()
          and not (DB / "controller.db").exists(), "fresh restore required")
    profile = s.preflight()
    check(profile["cpus"] == args.cpus and len(Path("/proc/swaps").read_text().splitlines()) == 1, "guest resources")
    check(shutil.disk_usage(DB).free >= 8 << 30, "disk space")
    nft = cmd("nft", "list", "ruleset")
    check(nft.count("policy drop;") == 3, "guard rules")
    rows = list(analysis.plan())[args.index * 5:args.index * 5 + 5]
    engine = Engine(rows[0]["engine"])
    engine.closed()
    print("vCPUs", args.cpus, flush=True)
    print("Guest", profile["kernel"], profile["systemd"], "pilot" if args.pilot else "series", flush=True)
    for row in rows:
        window(engine, row, args.pilot)
    cmd("systemctl", "stop", engine.unit)
    if not engine.sk:
        cmd("systemctl", "stop", docker.RUNTIME)
    engine.running = False
    engine.closed()
    check(cmd("nft", "list", "ruleset") == nft, "firewall drift")
    cmd("sha256sum", "--quiet", "-c", "trial.sha256")
    print("PASS guest", args.index, flush=True)


if __name__ == "__main__":
    main()
