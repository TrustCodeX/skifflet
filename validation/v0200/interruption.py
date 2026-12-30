"""Eight one-shot checkpoints, only in the trial-barriers guest build."""

import json
import os
import signal
import sqlite3
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
import parallel_projects as p
import policy

g = p.g
t = p.t
STEPS = (
    "before-reservation",
    "after-reservation",
    "before-transfer",
    "after-transfer",
    "before-start",
    "after-start",
    "before-receipt",
    "after-receipt",
)


def generate():
    config = json.load(sys.stdin)
    source = Path("refs").read_text().splitlines()[1]
    Path("writer.yaml").write_text(f"""name: writer
services:
  stock:
    image: "{source}"
    pull_policy: never
    entrypoint: ["/bin/sh"]
    command: ["-ec", "echo start >>/records/log; exec /inventory stock"]
    environment: {{QUANTITY: "42"}}
    read_only: true
    volumes: [records:/records]
    ports: ["127.0.0.1:18080:7070"]
volumes:
  records: {{}}
""")
    revision = policy.revision(policy.model("writer.yaml"))
    config["projects"] = {revision: {"users": {"stock": 65528}}}
    print(json.dumps(config, indent=2))


def pid():
    owner = int(g.output("systemctl", "show", g.UNIT, "-p", "MainPID", "--value"))
    assert (
        owner > 1 and Path(f"/proc/{owner}/exe").resolve() == g.BIN / "skifflet-engine"
    )
    return owner


def crash(step, command=None):
    marker = g.STATE / ("pause-change-" + step)
    owner = pid()
    guard = os.pidfd_open(owner)
    assert pid() == owner
    marker.touch(mode=0o600, exist_ok=False)
    client = subprocess.Popen(
        [
            g.BIN / "skifflet",
            "compose",
            "-f",
            *(command or ["writer.yaml", "restart", "stock"]),
            "--request",
            step,
            "--json",
        ],
        cwd=g.BIN,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        g.until(
            lambda: (
                not marker.exists()
                and Path(f"/proc/{owner}/stat")
                .read_text()
                .rsplit(") ", 1)[1]
                .startswith("T ")
            )
        )
        assert pid() == owner
        signal.pidfd_send_signal(guard, signal.SIGKILL)
        client.communicate(timeout=12)
        g.until(
            lambda: (
                not g.SOCK.exists()
                and not g.output("systemctl", "list-units", "--no-legend", g.UNIT)
            )
        )
        g.until(lambda: not g.output("ss", "-H", "-lnt", "sport = :18080"))
        g.start()
    finally:
        if marker.exists():
            marker.unlink()
        if client.poll() is None:
            client.terminate()
            client.communicate(timeout=5)
        try:
            signal.pidfd_send_signal(guard, signal.SIGCONT)
        except ProcessLookupError:
            pass
        os.close(guard)


def exercise():
    expected = 0
    volume = None
    for n, step in enumerate(STEPS):
        p.change("writer", "up", f"start{n}")
        g.until(lambda: p.rows("writer")["stock"]["health"] == "healthy")
        vid = t.volumes()["writer_records"]
        if volume is None:
            volume = vid
        assert vid == volume
        path = g.STATE / "volumes" / vid / "log"
        expected += 1
        assert path.read_bytes() == b"start\n" * expected
        crash(step)
        final = "ok" if step == "after-receipt" else "failed"
        reply = t.compose(
            "writer.yaml", "restart", "stock", "--request", step, outcome=final
        )
        assert reply == t.compose(
            "writer.yaml", "restart", "stock", "--request", step, outcome=final
        )
        g.until(lambda: p.ps("writer")["phase"] in ("partial", "failed"))
        p.change("writer", "down", f"remove{n}")
        if step in ("after-start", "before-receipt", "after-receipt"):
            expected += 1
        assert path.read_bytes() == b"start\n" * expected
        with sqlite3.connect(f"file:{g.STATE}/ledger.db?mode=ro", uri=True) as db:
            assert db.execute(
                "select count(*) from compose_receipts where project='writer' and request=?",
                (step,),
            ).fetchone() == (1,)
        print(step, final, "verified writes", expected)
    path.unlink()
    assert g.cli("volume", "rm", "writer_records", "--id", volume)["removed"]


if __name__ == "__main__":
    if sys.argv[1:] == ["generate"]:
        generate()
    else:
        p.run(exercise, ["writer"])
