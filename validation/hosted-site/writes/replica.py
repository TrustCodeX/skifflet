"""Private serial endpoint for the two offline Paçoca lab guests."""

import base64
import hashlib
import json
import os
import select
import sys
import termios
import time
import tty
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from site_reader import observe
from trial import launch

from orders import Replica, Store, check, valid


def serve(g):
    node = Path("role").read_text().strip()
    mode = Path("mode").read_text().strip()
    run = Path("run").read_text().strip()
    check(node in ("A", "B") and mode in ("initial", "return") and valid(run), "scope")
    path = Path("/trial") / run
    check(path.parent.is_mount(), "disk")
    if mode == "initial":
        path.mkdir(mode=0o700)
    check(path.is_dir() and not path.is_symlink(), "directory")
    launch(g, path, mode == "return")
    for _ in range(100):
        if g.cli("compose", "-f", "static/site.yaml", "ps")["phase"] == "running":
            break
        time.sleep(0.2)
    g.snapshot("a", "static")
    identity = observe(g)
    check(identity["revision"] == Path("revision").read_text().strip(), "revision")
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip().replace("-", "")
    store = Store(path / "orders.sqlite", run, node, mode == "initial")
    peer = Replica(store, boot)
    fd = os.open("/dev/ttyS1", os.O_RDWR | os.O_NOCTTY)
    tty.setraw(fd)
    attrs = termios.tcgetattr(fd)
    attrs[4] = attrs[5] = termios.B115200
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    print("S92 ready", flush=True)
    buf = b""
    until = time.monotonic() + 830
    while time.monotonic() < until:
        if not select.select([fd], [], [], 1)[0]:
            continue
        buf += os.read(fd, 256)
        check(len(buf) <= 1600, "frame")
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            scope, role, nonce, expected, args = json.loads(
                base64.b64decode(line, validate=True)
            )
            check((scope, role) == (run, node) and valid(nonce), "binding")
            if args == ["hello"]:
                check(observe(g) == identity, "identity changed")
                answer = dict(
                    **identity,
                    engine=hashlib.sha256(
                        (g.STATE / "identity").read_bytes()
                    ).hexdigest(),
                    boot=boot,
                )
            else:
                check(expected == boot, "boot")
                if args[0] in ("write", "mirror", "replay"):
                    check(observe(g) == identity, "unready")
                try:
                    answer = peer.call(*args)
                except ValueError as error:
                    if str(error) not in ("stale grant", "wrong writer", "wrong boot"):
                        raise
                    answer = str(error)
            frame = json.dumps([nonce, answer], separators=(",", ":")).encode() + b"\n"
            check(len(frame) <= 1024, "response")
            while frame:
                frame = frame[os.write(fd, frame) :]
    os.close(fd)


if __name__ == "__main__":
    import guest

    serve(guest)
