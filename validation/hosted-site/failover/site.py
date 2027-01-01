"""Run only on the verified, read-only Paçoca trial medium."""

import hashlib
import json
import os
import re
import select
import sys
import termios
import time
import tty
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from trial import launch, require

IMAGE = "fixture/site@sha256:65f78922c04336e460bdcba47ce21b7141b5664d66b5a85e81821cc2dfef466a"


def observe(g):
    items = g.cli("catalog", "--project", "samplea")["items"]
    require(len(items) == 1, "scope")
    m = items[0]
    require(
        m["project"] == "samplea"
        and m["service"] == "web"
        and m["phase"] == "running"
        and m["live_instance"]
        and m["image_digest"] == IMAGE.split("@")[1],
        "owner",
    )
    links = [b for b in m["bindings"] if b["kind"] == "loopback"]
    require(len(links) == 1, "missing port")
    b = links[0]
    require(
        b["address"] == "127.0.0.1"
        and b["port"] == 18080
        and b["target"] == 8080
        and b["protocol"] == "tcp",
        "binding",
    )
    body = g.get(timeout=1)
    require(body == "a-static", "site body")
    return {
        "instance": m["live_instance"],
        "invocation": m["invocation"],
        "revision": m["service_revision"],
        "binding": b["id"],
        "generation": m["generation"],
        "body": body,
    }


def run(g):
    role = Path("role").read_text().strip()
    mode = Path("mode").read_text().strip()
    trial = Path("run").read_text().strip()
    require(
        role in ("A", "B")
        and mode in ("initial", "return")
        and re.fullmatch("[0-9a-f]{32}", trial),
        "assignment",
    )
    path = Path("/trial") / trial
    require(path.parent.is_mount(), "disk")
    if mode == "initial":
        path.mkdir(mode=0o700)
    require(path.is_dir() and not path.is_symlink(), "state")
    launch(g, path, mode == "return")
    for _ in range(100):
        if g.cli("compose", "-f", "static/site.yaml", "ps")["phase"] == "running":
            break
        time.sleep(0.2)
    g.snapshot("a", "static")
    info = observe(g)
    info.update(
        node=role,
        run=trial,
        boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        engine=hashlib.sha256((g.STATE / "identity").read_bytes()).hexdigest(),
    )
    fd = os.open("/dev/ttyS1", os.O_RDWR | os.O_NOCTTY)
    tty.setraw(fd)
    attrs = termios.tcgetattr(fd)
    attrs[4] = attrs[5] = termios.B115200
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    print("S89 ready", json.dumps(info, separators=(",", ":")), flush=True)
    deadline = time.monotonic() + 800
    buf = b""
    while time.monotonic() < deadline:
        if not select.select([fd], [], [], 1)[0]:
            continue
        buf += os.read(fd, 128)
        require(len(buf) <= 256, "frame limit")
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            if not re.fullmatch(rb"[0-9a-f]{32}", line):
                continue
            fresh = observe(g)
            require(all(info[k] == v for k, v in fresh.items()), "identity drift")
            reply = (
                json.dumps(
                    dict(info, nonce=line.decode()), separators=(",", ":")
                ).encode()
                + b"\n"
            )
            while reply:
                reply = reply[os.write(fd, reply) :]
    os.close(fd)


if __name__ == "__main__":
    import guest

    run(guest)
