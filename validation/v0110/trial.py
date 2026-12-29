"""ADR 0049 acceptance checks. Only for a disposable amd64 guest."""

import json
import socket
import sqlite3
import struct
import subprocess
import sys
import uuid
from pathlib import Path

BIN = Path("/opt/skifflet-v0110")
sys.path.insert(0, str(BIN))
import guest as g

NODE = "node@sha256:b68355f52e69a1401b0dfa53f8655f4fe906cf92729e6a5a4b25966de109c975"
PYTHON = (
    "python@sha256:8f4d8ec8d5b2dfa4e337d6d8daf296a1f71203635ba2a1986873e3f617ec8391"
)


def pull():
    assert not g.cli("images")["items"]
    g.cli("pull", "node:22-alpine", outcome="rejected")
    for ref in (NODE, PYTHON):
        result = g.cli("pull", ref)
        assert not result["cached"] and result["digest"] == ref.split("@")[1]
        info = g.cli("image", "inspect", ref)
        assert info["digest"] == result["digest"] and len(info["layers"]) == 4
        assert 10 << 20 < info["compressed_layer_bytes"] <= 128 << 20
        print(
            ref.split("@")[0],
            info["compressed_layer_bytes"],
            "compressed bytes verified",
        )


def reject(options):
    # Send a direct request to exercise the controller independently of CLI parsing.
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(8)
        peer.connect(str(g.SOCK))

        def exchange(body):
            raw = json.dumps(body).encode()
            peer.sendall(struct.pack(">I", len(raw)) + raw)
            (n,) = struct.unpack(">I", peer.recv(4, socket.MSG_WAITALL))
            assert 0 < n <= 65536
            return json.loads(peer.recv(n, socket.MSG_WAITALL))

        version = exchange({"versions": [[0, 2]]})["version"]
        op = {
            "op": "run",
            "image": PYTHON,
            "command": ["python3", "-V"],
            "request": "invalid",
            "options": options,
        }
        assert exchange({"version": version, "operation": op})["outcome"] == "rejected"


def collect(token):
    g.cli("rm", token, "--request", "collect-" + token, outcome="accepted")
    g.until(lambda: g.cli("inspect", token, outcome="complete")["clean"])


RUN = uuid.uuid4().hex[:12]
LOCAL = ("127.0.0.1", 18080)
MAPPING = "127.0.0.1:18080:8080"
# Two price/quantity pairs, the same invoice as the earlier offline trial.
SQL = (
    "import http.server as h,sqlite3;"
    "d=sqlite3.connect(':memory:');"
    "H=h.BaseHTTPRequestHandler;"
    "H.do_GET=lambda s:(s.send_response(200),s.end_headers(),"
    "s.wfile.write(str(next(d.execute('SELECT 2*35+3*10'))[0]).encode()));"
    "h.HTTPServer(('',7070),H).serve_forever()"
)
JS = (
    "process.on('SIGTERM',()=>process.exit(0));let h=require('http');"
    "h.createServer((q,s)=>h.get('http://sales:7070/',r=>r.on('data',b=>{"
    "console.log('invoice '+b);s.end('total='+b)}))"
    ".on('error',e=>s.end(e.code))).listen(8080,'0.0.0.0')"
)
CLIENT = (
    "let h=require('http');require('dns').lookup('missing',{family:4},e=>console.log(e.code));"
    "h.get('http://sales:7070/',r=>r.on('data',b=>console.log('private '+b)))"
)


def service(key, db=False, publish=False, alias=None, outcome="accepted", client=False):
    label = alias or ("sales" if db else "api")
    opts = [
        "--network",
        "private",
        "--name",
        label,
        "--memory",
        "96m" if db else "192m",
    ]
    if publish:
        opts += ["-p", MAPPING]
    cmd = (
        [
            "python3",
            "-c",
            "import sys,signal;signal.signal(signal.SIGTERM,lambda *_:sys.exit(0));exec(sys.argv[1])",
            SQL,
        ]
        if db
        else ["node", "-e", CLIENT if client else JS]
    )
    assert all(len(s.encode()) <= 256 for s in cmd)
    return g.cli(
        "run",
        *opts,
        PYTHON if db else NODE,
        "--request",
        RUN + "-" + key,
        "--",
        *cmd,
        outcome=outcome,
    ).get("invocation")


def listeners():
    return g.output("ss", "-H", "-ltn", "sport = :18080")


def private():
    assert not listeners()
    try:
        with socket.create_connection(LOCAL, timeout=0.5):
            raise AssertionError("unexpected listener")
    except ConnectionRefusedError:
        pass


def request():
    with socket.create_connection(LOCAL, timeout=1) as sock:
        sock.sendall(
            b"GET /invoice HTTP/1.0\r\nHost: localhost\r\nConnection: close\r\n\r\n"
        )
        return sock.makefile("rb").read(1024)


def expect(body):
    assert [line.split()[3] for line in listeners().splitlines()] == ["127.0.0.1:18080"]

    def check():
        try:
            data = request()
        except OSError:
            return False
        return b" 200 " in data and data.endswith(body)

    g.until(check)
    print("Guest loopback /invoice", body.decode())


def live(token, alias, published=False, *, readonly=True):
    def running():
        view = g.cli("ps")["items"]
        return any(i["invocation"] == token and i["phase"] == "running" for i in view)

    g.until(running)
    info = g.cli("inspect", token)["network"]
    assert info["name"] == "private" and info["alias"] == alias and info["attached"]
    assert info["requested"] == (MAPPING if published else None)
    assert info["published"] == ("127.0.0.1:18080" if published else None)
    pid = g.output(
        "systemctl", "show", f"skifflet-{token}.service", "-p", "MainPID", "--value"
    )
    proc = Path("/proc") / pid
    proof = json.loads((g.STATE / token / "verified-network").read_bytes())
    assert proof["generation"] == info["generation"]
    for ns in ("net", "mnt", "pid"):
        assert (
            proof[ns]
            == (proc / "ns" / ns).stat().st_ino
            != Path("/proc/1/ns", ns).stat().st_ino
        )
    assert {
        line.split(":")[0].strip()
        for line in (proc / "net/dev").read_text().splitlines()[2:]
    } == {"lo", "eth0"}
    if alias == "sales":
        g.until(
            lambda: any(
                row.split()[1].endswith(":1B9E") and row.split()[3] == "0A"
                for row in (proc / "net/tcp").read_text().splitlines()[1:]
            )
        )
    for family in ("-4", "-6"):
        assert not g.output(
            "nsenter", "-n", "-t", pid, "ip", family, "route", "show", "default"
        )
    assert (proc / "root/etc/resolv.conf").read_text().splitlines() == [
        "nameserver 10.42.0.1",
        "options timeout:1 attempts:1",
    ]
    assert any(
        x.split()[4] == "/" and ("ro" if readonly else "rw") in x.split()[5].split(",")
        for x in (proc / "mountinfo").read_text().splitlines()
    )

    def secure(path, uid):
        fields = dict(
            line.split(":", 1) for line in (path / "status").read_text().splitlines()
        )
        assert fields["Uid"].split() == [uid] * 4 and fields["Gid"].split() == [uid] * 4
        assert int(fields["CapEff"], 16) == 0 and fields["NoNewPrivs"].strip() == "1"
        if uid == "65532":
            assert fields["Seccomp"].strip() == "2"

    secure(proc, "65532")
    workers = 0
    for helper in (
        (Path("/sys/fs/cgroup/system.slice") / g.UNIT / "cgroup.procs")
        .read_text()
        .split()
    ):
        path = Path("/proc") / helper
        # A transient systemctl child can finish after cgroup.procs is read.
        # Still require every persistent resolver and endpoint helper below.
        try:
            uid = path.stat().st_uid
        except FileNotFoundError:
            continue
        if uid == 65530:
            secure(path, "65530")
            assert (path / "ns/net").stat().st_ino == proof["bridge"]
            workers += 1
    assert workers == 1 + len(g.cli("ps")["items"])
    return proof


def finish(token, stop=True):
    if stop:
        g.cli("stop", token, "--request", "stop-" + token, outcome="accepted")
    view = g.cli("wait", token, outcome="complete")
    assert not view["network"]["attached"] and view["network"]["published"] is None
    collect(token)
    return view


def exercise(history):
    base = {"network": "private", "name": "api"}
    for opts in [
        {"network": "host", "name": "api"},
        {"name": "sales"},
        {"network": "private"},
        {"publish": MAPPING},
        {**base, "name": "a.b"},
        {**base, "publish": "0.0.0.0:18080:8080"},
        {**base, "publish": "127.0.0.1:18080:80"},
        {**base, "publish": MAPPING + "/udp"},
    ]:
        reject(opts)
    assert g.cli("ps", "-a")["items"] == history
    print("Eight direct API denials")
    private()
    with socket.socket() as guard:
        guard.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        guard.bind(LOCAL)
        guard.listen(1)
        guard.settimeout(1)
        service("published", publish=True, outcome="conflict")
        with socket.create_connection(LOCAL, timeout=1) as peer:
            conn, _ = guard.accept()
            with conn:
                conn.sendall(b"existing")
                assert peer.recv(32) == b"existing"
    assert g.cli("ps", "-a")["items"] == history
    print("Existing listener preserved")
    db = service("db", db=True)
    first = live(db, "sales")
    service("duplicate", alias="sales", outcome="conflict")
    private()
    client = service("private", client=True)
    result = finish(client, stop=False)
    assert result["result"]["code"] == 0, g.cli("logs", client)["lines"]
    g.until(lambda: {"private 100", "ENOTFOUND"} <= set(g.cli("logs", client)["lines"]))
    private()
    print("Private HTTP 100 and NXDOMAIN with closed guest port")
    web = service("published", publish=True)
    second = live(web, "api", True)
    assert (
        first["bridge"] == second["bridge"]
        and first["generation"] == second["generation"]
    )
    assert (
        len(
            {
                first["bridge"],
                first["net"],
                second["net"],
                Path("/proc/1/ns/net").stat().st_ino,
            }
        )
        == 4
    )
    assert service("published", publish=True) == web
    service("published", outcome="conflict")
    service("published", publish=True, alias="other", outcome="conflict")
    expect(b"total=100")
    assert finish(db)["result"]["code"] == 0
    expect(b"ENOTFOUND")
    new = service("replacement", db=True)
    assert new != db and live(new, "sales")["generation"] == first["generation"]
    g.cli("rm", db, "--request", "late-" + db, outcome="accepted")
    expect(b"total=100")
    print("Replacement survived stale removal")
    subprocess.run(
        ["systemctl", "kill", "--kill-whom=main", "--signal=KILL", g.UNIT],
        check=True,
        timeout=5,
    )
    g.until(lambda: not g.SOCK.exists() and not listeners())
    private()
    g.until(lambda: not g.output("systemctl", "list-units", "--no-legend", g.UNIT))
    g.start()
    for token in (web, new):
        assert finish(token, stop=False)["stop_requested"]
    assert service("published", publish=True) == web
    private()
    print("Controller loss closed port and historical replay stayed detached")
    last = service("fresh-db", db=True)
    assert live(last, "sales")["generation"] != first["generation"]
    fresh = service("fresh-api", publish=True)
    live(fresh, "api", True)
    expect(b"total=100")
    assert finish(fresh)["result"]["code"] == 0
    private()
    assert finish(last)["result"]["code"] == 0
    for ref in (NODE, PYTHON):
        g.cli("rmi", ref)


def main():
    assert sys.argv[1:] in (["pull"], ["run"]) and g.BIN == BIN
    online = sys.argv[1] == "pull"
    g.check_guest()
    g.idle()
    assert g.STATE.exists() != online
    prior = 0
    if not online:
        with sqlite3.connect(f"file:{g.STATE}/ledger.db?mode=ro", uri=True) as db:
            previous = db.execute("select resolved,progress from attempts").fetchall()
            assert all(r and json.loads(p)["clean"] for r, p in previous)
            prior = len(previous)
    before = g.snapshot()
    try:
        session = g.start(online)
        assert ("private-network" in session["capabilities"]) != online
        if online:
            pull()
        else:
            exercise(g.cli("ps", "-a")["items"])
    finally:
        if not g.SOCK.exists() and not online:
            g.start()
        try:
            for item in g.cli("ps", "-a")["items"]:
                if item["clean"]:
                    continue
                token = item["invocation"]
                print("Cleanup", item["phase"], g.cli("logs", token)["lines"][-4:])
                g.cli("stop", token, "--request", "cancel-" + token, outcome="accepted")
                g.cli("wait", token, outcome="complete")
                collect(token)
        finally:
            g.stop()
    if not online:
        with sqlite3.connect(f"file:{g.STATE}/ledger.db?mode=ro", uri=True) as db:
            assert db.execute("pragma integrity_check").fetchone() == ("ok",)
            records = db.execute("select resolved,progress from attempts").fetchall()
            assert len(records) == prior + 6 and all(
                r and json.loads(p)["clean"] for r, p in records
            )
        assert not list((g.STATE / "images").iterdir()) and not list(
            g.STATE.glob("*/runtime/*")
        )
        assert not list(
            Path("/sys/fs/cgroup/skifflet.slice").glob("skifflet-*.service")
        )
        print("Six clean attempts, SQLite OK")
    g.check_guest()
    g.idle()
    assert g.snapshot() == before
    print("No guest network drift")


if __name__ == "__main__":
    main()
