"""Guest-only checks for ADR 0047. Use a fresh deployment per policy."""

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

BIN = Path("/opt/skifflet-v090")
sys.path.insert(0, str(BIN))
import guest as g

# Independent preflight expectations. Only the test harness reads these.
ALPINE = "alpine:latest"
OTHER = "alpine:3.22"
BUSY = "busybox:1.37.0-musl"
HELLO = "hello-world@sha256:d1a8d0a4eeb63aff09f5f34d4d80505e0ba81905f36158cc3970d8e07179e59e"
PUBLIC = {
    ALPINE: "sha256:4982316723c1242097cdb63f1362899011d8f95168da8a619a774453b7d9e1c1",
    OTHER: "sha256:9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63",
    BUSY: "sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a",
}
STRICT = {HELLO: HELLO.split("@")[1]}


def verify(ref, digest):
    view = g.cli("image", "inspect", "docker.io/library/" + ref)
    assert view["digest"] == digest and view["tag"] == "library/" + ref, view
    assert view["image"] == "oci@" + digest
    return view


def pull(cases):
    assert not g.cli("images")["items"]
    for invalid in (
        "https://other.example/path",
        "org/repo:tag?query",
        "a/../b",
        "invalid@sha256:123",
    ):
        g.cli("pull", invalid, outcome="rejected")
    if cases == STRICT:
        for denied in (
            "hello-world",
            "hello-world:latest",
            HELLO.replace("hello-world", "busybox"),
        ):
            g.cli("pull", denied, outcome="rejected")
    for ref, pin in cases.items():
        result = g.cli("pull", ref)
        assert not result["cached"] and result["digest"] == pin
        verify(ref, pin)
        print("Cold import", ref, pin)
    first = next(iter(cases))
    assert g.cli("pull", "docker.io/library/" + first)["cached"]
    verify(first, cases[first])
    print("Repeated verified pull", first)


def finish(receipt):
    token = receipt["invocation"]
    result = g.cli("wait", token, outcome="complete")
    assert result["result"]["code"] == 0 and result["revision"] == PUBLIC[OTHER]
    g.cli("rm", token, "--request", "collect-trial", outcome="accepted")
    g.until(lambda: g.cli("inspect", token, outcome="complete")["clean"])


def commands():
    g.run(ALPINE, "nodefault", outcome="rejected")
    g.run(ALPINE, "missing", "--", "no-such-executable", outcome="rejected")
    g.run(ALPINE, "attachment", "--network", "lab", "--", "web", outcome="rejected")
    g.run(ALPINE, "volume", "--volume", "x:/data", "--", "write", outcome="rejected")
    assert not g.cli("ps", "-a")["items"]
    g.foreground(
        "alpine", "echo", "$(id)", "a b", "--json", expected="$(id) a b --json"
    )
    g.foreground(BUSY, "printf", "%s/%s", "new", "command", expected="new/command")
    g.foreground(
        OTHER, "sh", "-c", 'echo "uid=$(id -u)"; exit 37', expected="uid=65532", code=37
    )
    g.foreground("docker.io/library/" + ALPINE, "/bin/uname", "-m", expected="x86_64")
    print("Literal arguments, custom programs and shell exit code verified")
    g.shell("exit")
    receipt = g.run(OTHER, "sleep", "--", "sleep", "5")
    assert g.run(OTHER, "sleep", "--", "sleep", "5") == receipt
    g.live(receipt)
    g.cli("rmi", OTHER, outcome="conflict")
    g.run(OTHER, "sleep", "--", "echo", "different", outcome="conflict")
    finish(receipt)
    print("Receipt replay, runtime isolation and image lease verified")


def defaults():
    g.run(HELLO, "override", "--", "/hello", outcome="rejected")
    g.run("hello-world", "legacy", outcome="rejected")
    assert not g.cli("ps", "-a")["items"]
    r = subprocess.run(
        [BIN / "skifflet", "run", HELLO],
        text=True,
        capture_output=True,
        check=True,
        timeout=40,
    )
    assert "Hello from Docker!" in r.stdout
    print("Pinned image default verified, legacy alias and overrides rejected")


def run(cases):
    assert len(g.cli("images")["items"]) == len(cases)
    for ref, pin in cases.items():
        before = verify(ref, pin)
        g.cli("pull", ref, outcome="unavailable")
        assert verify(ref, pin) == before
    if cases == STRICT:
        defaults()
    else:
        commands()
    for ref in cases:
        g.cli("rmi", ref)
    assert not g.cli("images")["items"]


def audit(cases):
    count = 1 if cases == STRICT else 6
    assert not list((g.STATE / "images").iterdir())
    assert not list(g.STATE.glob("*/runtime/*"))
    assert not list(Path("/sys/fs/cgroup/skifflet.slice").glob("skifflet-*.service"))
    with sqlite3.connect(f"file:{g.STATE}/ledger.db?mode=ro", uri=True) as db:
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)
        rows = db.execute("select resolved,progress from attempts").fetchall()
        assert len(rows) == count and all(r and json.loads(p)["clean"] for r, p in rows)
    print(count, "attempts resolved and clean")


def main():
    assert BIN == g.BIN and not (BIN / "oci.json").exists()
    assert sys.argv[1:] in (["pull"], ["run"])
    online = sys.argv[1] == "pull"
    policy = json.loads((BIN / "hub.json").read_bytes())
    cases = STRICT if policy["require_digest"] else PUBLIC
    g.check_guest()
    g.idle()
    assert g.STATE.exists() != online
    before = g.snapshot()
    session = g.start(online)
    try:
        assert g.cli("info")["hub_policy"] == policy
        assert "public-hub" in session["capabilities"]
        assert ("terminal" in session["capabilities"]) == policy["allow_terminal"]
        if online:
            pull(cases)
        else:
            run(cases)
    finally:
        try:
            for item in g.cli("ps")["items"]:
                token = item["invocation"]
                g.cli("stop", token, "--request", "cancel-" + token, outcome="accepted")
                g.cli("wait", token, outcome="complete")
                g.cli("rm", token, "--request", "cleanup-" + token, outcome="accepted")
                g.until(
                    lambda token=token: g.cli("inspect", token, outcome="complete")[
                        "clean"
                    ]
                )
        finally:
            g.stop()
    g.check_guest()
    g.idle()
    if not online:
        # Reopen without any cached image. Historical identity must survive rmi.
        g.start()
        try:
            history = g.cli("ps", "-a")["items"]
            assert len(history) == (1 if cases == STRICT else 6)
            for row in history:
                view = g.cli("inspect", row["invocation"], outcome="complete")
                assert view["revision"] in cases.values() and view["clean"]
        finally:
            g.stop()
        g.check_guest()
        g.idle()
        audit(cases)
    assert before == g.snapshot()
    print("Guest network baseline unchanged")


if __name__ == "__main__":
    main()
