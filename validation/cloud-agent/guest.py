"""Run only inside the approved disposable, offline guest."""

import http.client
import http.server
import json
import os
import re
import socket
import sqlite3
import ssl
import stat
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

def account_id(flag):
    return int(subprocess.check_output(["/usr/bin/id", flag, "trustcode-cloud-agent"]))


agent_uid = account_id("-u")
agent_gid = account_id("-g")
control_uid = 991 if agent_uid != 991 else 992
base = Path("/opt/skifflet-v0380")
sock = "/run/skifflet/delegated.sock"
state = Path("/var/lib/skifflet-v0380")
trial = Path("/trial") / Path("run").read_text().strip()
initial = Path("mode").read_text().strip() == "initial"
refs = Path("refs").read_text().splitlines()


managed = None
if Path("cuts").is_file():
    assert Path("cuts").read_text().strip() in ("0", "3")
    import runpy
    managed = runpy.run_path("managed_trial.py")
    loop_checks = None
    if sys.argv[1:] != ["probe"] and Path("loop.json").is_file():
        loop_checks = runpy.run_path("loop_trial.py")
        loop_data = loop_checks["prepare"]()
    initial = not trial.exists()


def log(*args):
    print("S93", *args, flush=True)


class Registry(http.server.BaseHTTPRequestHandler):
    manifests = 0
    auth = None

    def do_GET(self):
        if Registry.auth and not Registry.auth.authorize(self):
            return
        if "/manifests/" in self.path:
            Registry.manifests += 1
        match = re.fullmatch(
            "/v2/acme/site/(manifests|blobs)/sha256:([a-f0-9]{64})", self.path
        )
        if not match or not (Path("registry") / match[2]).is_file():
            self.send_error(404)
            return
        data = (Path("registry") / match[2]).read_bytes()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        log("registry", match[1], len(data))


def api(operation, uid=agent_uid, path=sock):
    return subprocess.run(
        [sys.executable, "-IBu", __file__, "probe"],
        input=json.dumps([operation, uid, path]).encode(),
        timeout=7,
    ).returncode


def probe(operation, uid, path):
    if uid in (0, agent_uid, control_uid):
        try:
            os.setgroups([])
            os.setgid(agent_gid if uid == agent_uid else uid)
            os.setuid(uid)
            if operation["op"] == "read-token":
                try:
                    os.close(os.open(operation["path"], os.O_RDONLY))
                except PermissionError:
                    os._exit(13)
                os._exit(9)
            if operation["op"] == "write":
                os.close(os.open(base / "hub.json", os.O_WRONLY))
                os._exit(9)
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(4)
                s.connect(path)
                peer = s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                assert struct.unpack("3i", peer)[1] == 0
                f = s.makefile("rb")

                def exchange(obj):
                    raw = json.dumps(obj).encode()
                    s.sendall(len(raw).to_bytes(4, "big") + raw)
                    return json.loads(f.read(int.from_bytes(f.read(4), "big")))

                session = exchange({"versions": [[0, 2]]})
                assert "compose-delegation:1" in session["capabilities"]
                if operation.get("action", {}).get("command") == "up":
                    operation["project"]["_policy"] = next(
                        v.split(":")[1]
                        for v in session["capabilities"]
                        if v.startswith("compose-policy:")
                    )
                report = operation.pop("_report", False)
                reply = exchange({"version": [0, 2], "operation": operation})
                if report:
                    print(json.dumps(reply), flush=True)
                    os._exit(0)
                log(
                    "reply",
                    operation["op"],
                    reply.get("outcome"),
                    len(reply.get("items", [])),
                )
                if operation["op"] == "catalog":
                    os._exit(10 + len(reply["items"]))
                if reply["outcome"] == "unavailable":
                    os._exit(12)
                if reply["outcome"] == "pending":
                    os._exit(8)
                if reply["outcome"] in ("failed", "conflict", "ok"):
                    os._exit({"failed": 5, "conflict": 6, "ok": 7}[reply["outcome"]])
                os._exit(0 if reply["outcome"] in ["denied", "rejected"] else 9)
        except (OSError, ValueError):
            os._exit(3)
        os._exit(4)
    raise ValueError("unexpected test identity")


def serving():
    found = []
    for port in range(20000, 20004):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
        try:
            c.request("GET", "/")
            r = c.getresponse()
            if r.status == 200:
                found.append(r.read(32).decode())
        except OSError:
            pass
        finally:
            c.close()
    return sorted(found)


def run():
    assert (
        trial.parent == Path("/trial")
        and trial.parent.is_mount()
        and re.fullmatch("[a-f0-9]{32}", trial.name)
    )
    policy = json.loads(Path("policy.json").read_bytes())
    policy["client_uid"] = agent_uid
    rendered = json.dumps(policy).encode()
    if initial:
        trial.mkdir(mode=0o700)
        (trial / "state").mkdir(mode=0o700)
        with (trial / "policy").open("xb") as target:
            target.write(rendered)
            target.flush()
            os.fsync(target.fileno())
        os.sync()
    log("policy bytes", (trial / "policy").stat().st_size)
    assert (trial / "policy").read_bytes() == rendered
    subprocess.run(["mount", "--bind", str(trial / "state"), str(state)], check=True)
    if managed:
        if loop_checks:
            loop_checks["bound"](sys.modules[__name__])
        managed["before_start"](sys.modules[__name__])
    unit = "skifflet-v0380.service"
    if initial:
        assert not (base / "hub.json").exists()
        subprocess.run(["systemctl", "start", unit], check=False)
        time.sleep(1)
        assert subprocess.run(["systemctl", "is-failed", unit]).returncode == 0
        assert not Path(sock).exists()
        subprocess.run(["systemctl", "reset-failed", unit], check=True)
        log("missing delegation refused")
        wrong = dict(policy, client_uid=control_uid)
        (base / "hub.json").write_text(json.dumps(wrong))
        (base / "hub.json").chmod(0o444)
        subprocess.run(["systemctl", "start", unit], check=False)
        time.sleep(1)
        assert subprocess.run(["systemctl", "is-failed", unit]).returncode == 0
        assert not Path(sock).exists() and not (state / "cloud.scope").exists()
        subprocess.run(["systemctl", "reset-failed", unit], check=True)
        log("mismatched agent UID refused")
    subprocess.run(
        ["install", "-m0444", str(trial / "policy"), str(base / "hub.json")], check=True
    )
    if initial:
        # The missing-policy start also ran ExecStartPre. Require recreation.
        Path(sock).parent.rmdir()
    assert not Path(sock).parent.exists()
    if initial:
        with open("/etc/hosts", "a") as hosts:
            hosts.write("\n127.0.0.1 registry.example\n")
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-subj",
                "/CN=registry.example",
                "-addext",
                "subjectAltName=DNS:registry.example",
                "-days",
                "1",
                "-keyout",
                "/run/registry.key",
                "-out",
                str(base / "registry.pem"),
            ],
            stderr=subprocess.DEVNULL,
            check=True,
        )
        (base / "registry.pem").chmod(0o444)
        if Path("private_registry.py").exists():
            import runpy

            Registry.auth = runpy.run_path("private_registry.py")["PrivateRegistry"](sys.modules[__name__])
        registry = http.server.HTTPServer(("127.0.0.1", 443), Registry)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(base / "registry.pem", "/run/registry.key")
        registry.socket = ctx.wrap_socket(registry.socket, server_side=True)
        threading.Thread(target=registry.serve_forever, daemon=True).start()
    subprocess.run(["systemctl", "start", "skifflet-v0380"], check=True)
    for _ in range(80):
        if Path(sock).is_socket():
            break
        time.sleep(0.1)
    assert Path(sock).is_socket(), "socket"
    folder = Path(sock).parent.lstat()
    listener = Path(sock).lstat()
    assert stat.S_ISDIR(folder.st_mode) and folder.st_uid == folder.st_gid == 0
    assert stat.S_IMODE(folder.st_mode) == 0o755
    assert stat.S_ISSOCK(listener.st_mode) and listener.st_uid == agent_uid
    assert stat.S_IMODE(listener.st_mode) == 0o600
    log("socket ownership and modes verified", agent_uid)
    cat = {"op": "catalog", "project": None}
    assert api(cat, control_uid) == 3 and api(cat, agent_uid, "/run/skifflet-v0380/api.sock") == 3
    if managed:
        subprocess.run(["systemctl", "start", "skifflet-v0380-drain.service"], check=True)
        if not initial:
            return managed["check"](sys.modules[__name__])
    if not initial:
        for _ in range(60):
            if serving() == ["a-static"]:
                break
            time.sleep(0.5)
        log("cold", serving())
        assert api(cat) == 11 and serving() == ["a-static"]
        log("recovered")
        time.sleep(180)
        return
    assert api({"op": "write"}) == 3
    assert api(cat, 0) == 3
    assert api(cat) == 10
    name = "tcc-" + "1" * 32
    model = {
        "name": name,
        "networks": {
            "private": {
                "name": name + "_private",
                "internal": True,
                "driver": "bridge",
                "ipam": {},
            }
        },
        "services": {
            "web": {
                "image": refs[0],
                "command": None,
                "entrypoint": None,
                "pull_policy": "never",
                "read_only": True,
                "mem_limit": "64m",
                "cpus": "0.250",
                "pids_limit": 64,
                "networks": {"private": None},
                "ports": [
                    {
                        "host_ip": "127.0.0.1",
                        "published": "20000",
                        "target": 8080,
                        "mode": "ingress",
                        "protocol": "tcp",
                    }
                ],
            }
        },
    }
    for key, value in [
        ("cpus", "0.501"),
        ("mem_limit", "65m"),
        ("pids_limit", 65),
        ("command", ["sh"]),
        ("user", "0"),
        ("volumes", ["/host:/data"]),
    ]:
        bad = json.loads(json.dumps(model))
        bad["services"]["web"][key] = value
        assert (
            api(
                {
                    "op": "compose",
                    "project": bad,
                    "action": {"command": "up", "request": "refuse-" + key},
                }
            )
            == 0
        )
    assert api(cat) == 10
    assert api({"op": "pull", "image": refs[0].replace("acme", "other")}) == 0
    assert api({"op": "policy", "action": {}}) == 0
    assert (
        api(
            {
                "op": "compose",
                "project": {"name": "operator"},
                "action": {"command": "ps"},
            }
        )
        == 0
    )
    log("denials passed")
    if Registry.auth:
        if managed:
            Registry.auth.install(Registry.auth.values[0])
        else:
            Registry.auth.negative()

    def launch(name, uid, args):
        return subprocess.Popen(
            [
                "/usr/bin/setpriv",
                f"--reuid={uid}",
                f"--regid={agent_gid if uid == agent_uid else uid}",
                "--clear-groups",
                "--no-new-privs",
                str(base / name),
                *args,
            ],
            cwd="/",
            stdout=subprocess.PIPE if name == "lab-control" else None,
            env={"PATH": "/usr/bin:/bin", "RUST_LOG": "warn"},
            text=True,
        )

    ctl = launch("lab-control", control_uid, refs)
    first = ctl.stdout.readline()
    assert first.startswith("READY "), first[:70]
    directory = Path("/run/test-agent")
    directory.mkdir(mode=0o700)
    os.chown(directory, agent_uid, agent_gid)
    cfg = base / "config.json"
    cfg.write_text(
        json.dumps(
            dict(
                endpoint=first.split()[1],
                state_dir=str(directory),
                engine_socket=sock,
                engine_uid=0,
                ports=[20000, 20003],
                start_timeout_ms=15000,
            )
        )
    )
    cfg.chmod(0o444)
    agent = launch("trustcode-cloud-agent", agent_uid, [str(cfg)])
    if managed:
        return managed["check"](sys.modules[__name__], agent, ctl)
    if Path("capacity.py").exists():
        import runpy

        return runpy.run_path("capacity.py")["qualify"](
            sys.modules[__name__], ctl, agent, model, cat
        )
    if Path("crash").exists():
        db = sqlite3.connect(f"file:{state}/ledger.db?mode=ro", uri=True, isolation_level=None)
        query = """SELECT r.request,r.generation,m.model,p.phase
                   FROM compose_receipts r JOIN oci_projects p USING(generation)
                   JOIN oci_models m ON m.revision=p.revision WHERE r.action='up'"""
        end = time.monotonic() + 35
        while time.monotonic() < end:
            row = db.execute(query).fetchone()
            if row:
                break
            time.sleep(0.005)
        assert row and row[3] == "starting", row and row[3]
        agent.kill()
        agent.wait(timeout=3)
        subprocess.run(["systemctl", "kill", "--kill-whom=main", "--signal=KILL", unit], check=True)
        log("interrupted", row[3])
        db.close()
        subprocess.run(["systemctl", "stop", unit], check=False)
        subprocess.run(["systemctl", "start", unit], check=True)
        time.sleep(2)
        assert api(cat) == 11
        model = json.loads(row[2])
        action = {"command": "up", "request": row[0]}
        assert api({"op": "compose", "project": model, "action": action}) == 5
        model["services"]["web"]["cpus"] = "0.300"
        assert api({"op": "compose", "project": model, "action": action}) == 6
        assert api({"op": "pull", "image": refs[0]}) == 7
        agent = launch("trustcode-cloud-agent", agent_uid, [str(cfg)])
        time.sleep(5)
        db = sqlite3.connect(f"file:{state}/ledger.db?mode=ro", uri=True)
        rows = db.execute(query).fetchall()
        count = db.execute("SELECT count(*) FROM attempts").fetchone()[0]
        log("replay", len(rows), count, [r[3] for r in rows], agent.poll())
        assert len(rows) == count == 1 and rows[0][:3] == row[:3]
        assert agent.poll() is None
        assert Registry.manifests == 1
        log("crash checked")
        time.sleep(90)
        return
    for step, expected in enumerate(["a-static", "b-static", "a-static"]):
        line = ctl.stdout.readline().strip()
        log("step", step, line[:90], agent.poll())
        assert line == f"STEP {step} Succeeded"
        for _ in range(25):
            if serving() == [expected]:
                break
            time.sleep(0.15)
        log("serving", serving())
        assert serving() == [expected] and api(cat) == 11
        if Registry.auth:
            Registry.auth.verify(step, agent)
    assert ctl.wait(timeout=15) == 0
    assert Registry.manifests == 2
    agent.kill()
    agent.wait()
    time.sleep(1)
    assert serving() == ["a-static"]
    os.sync()
    log("ready")
    time.sleep(240)


if sys.argv[1:] == ["probe"]:
    probe(*json.load(sys.stdin))
    sys.exit(1)

try:
    run()
finally:
    subprocess.run(
        ["journalctl", "-u", "skifflet-v0380", "-n", "15", "--no-pager"], check=False
    )
