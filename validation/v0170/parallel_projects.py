"""Run on a fresh disposable guest, using only locally staged fixtures."""

import http.client
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
import trial as t

g = t.g


def ps(name):
    return t.compose(name + ".yaml", "ps")


def rows(name):
    return {r["service"]: r for r in ps(name)["items"]}


def change(name, op, key, outcome="ok"):
    return t.change(name + ".yaml", op, key, outcome)


def check():
    client = http.client.HTTPConnection("127.0.0.1", 18080, timeout=3)
    try:
        client.request("GET", "/")
        assert client.getresponse().read() == b"warehouse:42"
    finally:
        client.close()


def exercise():
    cycle = t.read("west.yaml", "config")
    cycle["services"]["stock"]["depends_on"] = {
        "report": {"condition": "service_started", "required": True}
    }
    t.submit(cycle, "cycle", "rejected")
    t.submit(t.read("east.yaml", "config"), "same", "pending")
    g.until(lambda: rows("east")["stock"]["health"] == "healthy")
    held = rows("east")["report"]
    assert held["phase"] == "held" and held["instance"] is None
    assert "migrate" in held["blocked_by"] and not held["bindings"]
    change("collision", "up", "occupied", "conflict")
    assert not rows("collision")
    change("west", "up", "same")
    g.until(lambda: rows("west")["report"]["health"] == "healthy")
    east, west = rows("east"), rows("west")
    assert east["report"]["phase"] == "held"
    assert east["stock"]["service_id"] != west["stock"]["service_id"]
    assert not {r["invocation"] for r in east.values()}.intersection(
        r["invocation"] for r in west.values()
    )
    change("third", "up", "full", "conflict")
    first = change("west", "down", "old")
    assert rows("east")["report"]["phase"] == "held"
    print(
        "West started and stopped during the east gate. Port and capacity conflicts refused."
    )
    change("east", "up", "same")
    g.until(lambda: rows("east")["report"]["health"] == "healthy")
    assert rows("east")["migrate"]["exit"] == 0
    check()
    second = change("west", "up", "again")
    assert first["generation"] != second["generation"]
    assert change("west", "down", "old") == first
    assert ps("west")["generation"] == second["generation"]
    check()
    change("east", "down", "east-stop")
    change("broken", "up", "bad", "failed")
    g.until(lambda: ps("broken")["phase"] == "failed")
    assert rows("west")["stock"]["health"] == "healthy"
    print("Replayed teardown, two required edges and failed prerequisite verified.")


def interruption():
    t.submit(t.read("east.yaml", "config"), "interrupt", "pending")
    g.until(lambda: rows("east")["stock"]["health"] == "healthy")
    held = rows("east")["report"]
    assert held["phase"] == "held"
    pid = int(g.output("systemctl", "show", g.UNIT, "-p", "MainPID", "--value"))
    assert pid > 1 and Path(f"/proc/{pid}/exe").resolve() == g.BIN / "skifflet-engine"
    subprocess.run(
        ["systemctl", "kill", "--kill-whom=main", "--signal=KILL", g.UNIT],
        check=True,
        timeout=5,
    )
    g.until(
        lambda: (
            not g.SOCK.exists()
            and not g.output("systemctl", "list-units", "--no-legend", g.UNIT)
        )
    )
    g.start()
    g.until(lambda: ps("east")["phase"] == "failed")
    change("east", "up", "interrupt", "failed")
    assert not g.output("ss", "-H", "-lnt", "sport = :18080")
    print("Interrupted start failed closed on replay with the port released.")


def run(test, names):
    g.check_guest()
    g.idle()
    before = g.snapshot()
    g.start()
    try:
        assert g.cli("pull", t.STOCK)["digest"] == t.STOCK.split("@")[1]
        test()
    finally:
        try:
            for name in names:
                if ps(name)["phase"] != "down":
                    change(name, "down", name + "-cleanup")
        finally:
            g.stop()
    assert before == g.snapshot()
    print("Clean attempts:", t.ledger())


if __name__ == "__main__":
    run(exercise, ["broken", "east", "west", "collision", "third"])
    run(interruption, ["east"])
