"""ADR 0091 guest supervisor. Use the verified lab payload only."""

import http.client
import json
import os
import re
import secrets
import select
import socket
import subprocess
import sys
import threading
import time
import tty
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import guest
from site_reader import observe
from trial import launch, require

ROOT = Path("/run/site91")


def log(message):
    print("S91", message, flush=True)


def serve(reader, identity, stop):
    with reader:
        reader.settimeout(1)
        while not stop.is_set():
            try:
                stream, _ = reader.accept()
            except TimeoutError:
                continue
            with stream:
                try:
                    current = observe(guest)
                    require(current == identity, "owner changed")
                    stream.sendall(current["body"].encode())
                except BrokenPipeError:
                    continue
                except (
                    OSError,
                    RuntimeError,
                    ValueError,
                    TypeError,
                    KeyError,
                    subprocess.SubprocessError,
                ):
                    stop.set()
                    return


def start(name, uid, *args):
    subprocess.run(
        [
            "systemd-run",
            "--quiet",
            "--unit",
            name,
            "--property=NetworkNamespacePath=/run/netns/site91",
            "--property=NoNewPrivileges=yes",
            "--property=MemoryMax=128M",
            "--property=CPUQuota=50%",
            "--property=TasksMax=32",
            "--property=LimitCORE=0",
            "--property=Type=exec",
            "--property=RuntimeMaxSec=900",
            "--property=BindReadOnlyPaths=/run/site91/resolv.conf:/etc/resolv.conf",
            "--setenv=GOMAXPROCS=2",
            "--setenv=HOME=/nonexistent",
            *[a for a in args if a.startswith("--setenv=")],
            "/usr/bin/setpriv",
            f"--reuid={uid}",
            f"--regid={uid}",
            "--clear-groups",
            "--no-new-privs",
            *[a for a in args if not a.startswith("--setenv=")],
        ],
        check=True,
    )

    time.sleep(0.2)
    pid = guest.run("systemctl", "show", "-P", "MainPID", name)
    status = Path("/proc", pid, "status").read_text()
    require(
        next(x for x in status.splitlines() if x.startswith("Uid:")).split()[1:]
        == [str(uid)] * 4,
        "service identity",
    )
    require(
        next(x for x in status.splitlines() if x.startswith("CapEff:")).split()[1]
        == "0000000000000000",
        "service capabilities",
    )


def receive():
    fd = os.open("/dev/ttyS1", os.O_RDWR | os.O_NOCTTY)
    try:
        tty.setraw(fd)
        log("isolated")
        data = b""
        deadline = time.monotonic() + 180
        while b"\n" not in data:
            require(
                time.monotonic() < deadline and len(data) < 2048, "delivery expired"
            )
            if select.select([fd], [], [], 1)[0]:
                data += os.read(fd, 256)
        require(
            re.fullmatch(rb"[A-Za-z0-9+/=_-]{60,1800}\n", data), "invalid credential"
        )
        path = ROOT / "token"
        with path.open("xb") as output:
            output.write(data.strip())
        path.chmod(0o400)
        os.chown(path, 62091, 62091)
    finally:
        os.close(fd)


def probe(host, placement):
    # Run the check in the connector namespace. No fallback to another origin.
    result = subprocess.run(
        [
            "ip",
            "netns",
            "exec",
            "site91",
            sys.executable,
            "-IB",
            __file__,
            "probe",
            host,
            placement,
        ],
        timeout=4,
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


def local(host, placement):
    nonce = secrets.token_hex(16)
    c = http.client.HTTPConnection("127.0.0.1", 18791, timeout=2)
    try:
        c.request(
            "GET", "/" + nonce, headers={"Host": host, "X-Forwarded-Proto": "https"}
        )
        r = c.getresponse()
        require(
            r.status == 200
            and r.read(32) == b"a-static"
            and r.getheader("X-Site-Placement") == placement
            and r.getheader("X-Site-Challenge") == nonce,
            "probe",
        )
    finally:
        c.close()


def run():
    require(Path("/trial").is_mount(), "storage")
    trial = Path("run").read_text().strip()
    require(re.fullmatch("[0-9a-f]{32}", trial), "assignment")
    mode = Path("mode").read_text().strip()
    require(mode in ("initial", "return"), "boot")
    directory = Path("/trial") / trial
    if mode == "initial":
        directory.mkdir(mode=0o700)
    require(directory.is_dir() and not directory.is_symlink(), "state")
    launch(guest, directory, mode == "return")
    for _ in range(100):
        if guest.cli("compose", "-f", "static/site.yaml", "ps")["phase"] == "running":
            break
        time.sleep(0.2)
    guest.snapshot("a", "static")
    identity = observe(guest)
    require(identity["revision"] == Path("revision").read_text().strip(), "revision")
    host = Path("authority").read_text().strip()
    placement = secrets.token_hex(16)
    reader = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    reader.bind(str(ROOT / "verified.sock"))
    os.chown(ROOT / "verified.sock", 62092, 62092)
    (ROOT / "verified.sock").chmod(0o600)
    reader.listen(4)
    stop = threading.Event()
    threading.Thread(target=serve, args=(reader, identity, stop), daemon=True).start()
    start(
        "site91-gateway",
        62092,
        "--setenv=SITE_AUTHORITY=" + host,
        "--setenv=SITE_PLACEMENT=" + placement,
        "/opt/site91/gw91",
    )
    time.sleep(0.5)
    require(probe(host, placement), "local admission")
    import hashlib

    log(
        json.dumps(
            {
                **identity,
                "placement": placement,
                "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                "engine": hashlib.sha256(
                    (guest.STATE / "identity").read_bytes()
                ).hexdigest(),
            },
            separators=(",", ":"),
        )
    )
    receive()
    require(probe(host, placement), "local readiness")
    start(
        "site91-tunnel",
        62091,
        "/opt/site91/cloudflared91",
        "tunnel",
        "--no-autoupdate",
        "--metrics",
        "127.0.0.1:18792",
        "--protocol",
        "http2",
        "--edge-ip-version",
        "4",
        "run",
        "--token-file",
        str(ROOT / "token"),
    )
    log("started")
    try:
        while not stop.wait(2):
            if not probe(host, placement):
                break
            if subprocess.run(
                ["systemctl", "is-active", "--quiet", "site91-tunnel"], check=False
            ).returncode:
                break
    finally:
        subprocess.run(["systemctl", "stop", "site91-tunnel"], timeout=12, check=True)
        log("withdrawn")
    raise RuntimeError("placement unavailable")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "probe":
        local(*sys.argv[2:])
    else:
        run()
