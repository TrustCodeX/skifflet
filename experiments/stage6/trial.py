"""Fixed OCI trace on the dedicated Stage 6 VM. Run with python3 -I -B."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parent
STATE = Path("/var/lib/skifflet-stage6")
S1 = Path("/opt/skifflet-stage1")
PINNED = {
    S1 / "run.py": "bb2e75d01361bf05def7fefac39a81b16e25f1f5c088bf83b4e57496783f08bf",
    S1 / "skifflet-stage1": "7e2d3fa53144709fdc599cd879d46540c8215b35eb73a5abbd7430249718d7f9",
    S1 / "fixture": "85e638cc05357fb889078f283e07a390bcdf6f713a349fe08a570e8555148035",
    S1 / "config.template.json": "5aa722e2bb0f14bd602ddbea261354425152c52b8239bdc6beda480cf507c3dd",
    ROOT / "controller.py": "a062925a1ee8f5f5e3fc35219885d7c391e9e7f7f6a52b576c6ba4fd130d0f86",
    ROOT / "common.py": "d0b2de09b02ad420ce94dadc45e74cfc77a46e24dde76982b23f0be6f6a3cc5c",
}
MODES = ("off", "online", "disconnected", "stalled")


def preflight():
    if (os.getuid() or not sys.flags.isolated or ROOT.parent != Path("/opt/skifflet-stage6")
            or Path("/opt/s5").exists() or STATE.is_symlink() or STATE.stat().st_uid
            or STATE.stat().st_mode & 0o077):
        raise RuntimeError("requires the isolated Stage 6 installation")
    for file in [*PINNED, ROOT / "observe.py", ROOT / "catalog.py", Path(__file__)]:
        for part in (file, *file.parents):
            info = part.lstat()
            if part.is_symlink() or info.st_uid or info.st_mode & 0o022:
                raise RuntimeError("unsafe input")
        if file in PINNED and hashlib.sha256(file.read_bytes()).hexdigest() != PINNED[file]:
            raise RuntimeError("reviewed input changed")


def ledger(path):
    db = sqlite3.connect(path)
    db.executescript("""
        PRAGMA foreign_keys=ON;
        PRAGMA journal_mode=DELETE;
        PRAGMA synchronous=EXTRA;
        CREATE TABLE IF NOT EXISTS attempts(token TEXT PRIMARY KEY, intent TEXT NOT NULL,
            result TEXT, clean INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS bindings(token TEXT PRIMARY KEY REFERENCES attempts,
            instance TEXT UNIQUE NOT NULL, pid INTEGER NOT NULL, start TEXT NOT NULL, manager TEXT UNIQUE NOT NULL);
    """)
    for name, value in (("foreign_keys", 1), ("journal_mode", "delete"), ("synchronous", 3)):
        if db.execute("PRAGMA " + name).fetchone()[0] != value:
            db.close()
            raise RuntimeError("ledger settings")
    return db


def completed(db, case, profile):
    # The Stage 1 driver commits its own evidence before starting and after collection.
    series = uuid.uuid4().hex
    prior = set(s.BASE.iterdir())
    s.trial(case, series, profile)
    path, = set(s.BASE.iterdir()) - prior
    token = path.name
    intent = json.loads((path / "intent").read_text())
    result = ctl.evidence(token, "result")
    check(intent["run"] == series and intent["case"] == case and
          result["manager"] == ctl.evidence(token, "launcher")["manager"], "wrong trial")
    with db:
        db.execute("INSERT INTO attempts VALUES (?,?,?,1)", (token, json.dumps(intent), json.dumps(result)))
        if case == "before":
            check(not any((path / name).exists() for name in ("created", "handoff", "start")),
                  "unexpected creation")
        else:
            child = ctl.evidence(token, "created")
            check(child == ctl.evidence(token, "handoff") == ctl.evidence(token, "start")
                  and child["manager"] == result["manager"], "conflicting creation")
            db.execute("INSERT INTO bindings VALUES (?,?,?,?,?)",
                       (token, intent["reserved_instance"], int(child["pid"]), child["start"], child["manager"]))


def reader(folder, read_end, name):
    # The transient observer inherits only the pipe and output files. In
    # particular it never gets a path into the evidence tree or an open DB.
    options = ["DynamicUser=yes", "ProtectSystem=strict", "ProtectHome=yes", "PrivateDevices=yes",
               "PrivateNetwork=yes", "NoNewPrivileges=yes", "CapabilityBoundingSet=",
               "InaccessiblePaths=/var/lib/skifflet-stage1 /var/lib/skifflet-stage6 /run/systemd/private /run/dbus",
               "SystemCallFilter=~@network-io", "SystemCallErrorNumber=EPERM",
               "MemoryMax=48M", "TasksMax=4", "CPUQuota=25%",
               "RuntimeMaxSec=120s", "LimitFSIZE=128K", "LimitCORE=0", "Restart=no"]
    args = ["systemd-run", "--quiet", "--collect", "--wait", "--pipe", "--service-type=exec",
            "--unit=s6-reader-" + uuid.uuid4().hex]
    for option in options:
        args.extend(["-p", option])
    with (folder / name).open("xb") as output, (folder / (name + ".log")).open("xb") as log:
        return subprocess.Popen([*args, "/usr/bin/python3", "-I", "-B", ROOT / "catalog.py", "--isolated"],
                                stdin=read_end, stdout=output, stderr=log)


def channel(mode, folder, name):
    if mode == "off":
        return None, None, None
    r, w = os.pipe()
    os.set_blocking(w, False)
    check(os.fpathconf(w, "PC_PIPE_BUF") >= 4096, "frame atomicity")
    if mode == "stalled":
        # A real full kernel pipe, with an open read end that nobody drains.
        check(fcntl.fcntl(w, fcntl.F_SETPIPE_SZ, 4096) == 4096, "pipe capacity")
        return r, w, None
    child = reader(folder, r, name)
    os.close(r)
    return None, w, child


def run(mode, folder, profile):
    folder.mkdir()
    path = folder / "controller.db"
    db = ledger(path)
    active = {}
    history = []
    r, w, child = channel(mode, folder, "views.jsonl")

    def checkpoint():
        observed = ctl.recover(db)
        check(observed == active, "live identity changed")
        frame = snapshot(db, observed, len(history) + 1, s.BOOT)
        sent = offer(w, frame)
        history.append(dict(snapshot=frame, offered=sent))

    def launch():
        token = uuid.uuid4().hex
        home = s.BASE / token
        home.mkdir(mode=0o700)
        s.prepare(home, "term", token, profile)
        binding = ctl.launch(db, token)
        active[token] = binding
        checkpoint()
        return token

    def retire(token):
        ctl.stop(db, token, active[token])
        del active[token]
        checkpoint()

    completed(db, "before", profile)
    checkpoint()
    completed(db, "exit42", profile)
    checkpoint()
    first = launch()
    second = launch()
    if mode == "disconnected":
        os.close(w)
        w = None
    db.close()
    db = ledger(path)
    checkpoint()
    retire(first)
    replacement = launch()
    retire(second)
    retire(replacement)
    check(db.execute("PRAGMA integrity_check").fetchone() == ("ok",), "damaged ledger")
    db.close()
    # No reader acknowledgement or process wait occurs during the trace.
    if w is not None:
        os.close(w)
    if r is not None:
        os.close(r)
    s.save(folder / "history.json", history)
    if child:
        check(child.wait(timeout=10) == 0, "reader error after completion")
    if mode in ("stalled", "disconnected"):
        db = ledger(path)
        fresh = snapshot(db, ctl.recover(db), len(history) + 1, s.BOOT)
        db.close()
        s.save(folder / "fresh.json", fresh)
        _, new, child = channel("online", folder, "resync.jsonl")
        check(offer(new, fresh), "resync write")
        os.close(new)
        check(child.wait(timeout=10) == 0, "resync error")


if __name__ == "__main__":
    os.umask(0o077)
    preflight()
    sys.path.insert(0, str(ROOT))
    import controller as ctl
    from common import original as s
    from observe import check, offer, snapshot

    lock = os.open(s.BASE, os.O_DIRECTORY)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    profile = s.preflight()
    check(not ctl.cmd("systemctl", "list-units", "--all", "--plain", "--no-legend",
                      "skifflet-*.service"), "other workloads")
    root = STATE / uuid.uuid4().hex
    root.mkdir()
    s.save(root / "profile.json", profile)
    print("Private trial", root.name, flush=True)
    if sys.argv[1:] == ["--probe"]:
        _, output, child = channel("online", root, "probe.jsonl")
        check(offer(output, dict(version=1, sequence=1, as_of_ns=1, attempts=[])), "probe write")
        os.close(output)
        check(child.wait(timeout=10) == 0 and (root / "probe.jsonl").stat().st_size > 0, "probe failed")
        print("Isolated reader passed")
        sys.exit()
    check(sys.argv[1:] == ["--run"], "use --probe or --run")
    for mode in MODES:
        run(mode, root / mode, profile)
        print(mode, "trace complete", flush=True)
