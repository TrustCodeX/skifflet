"""Real offline four-service trial with a second project on the same controller."""

import concurrent.futures
import http.client
import json
import os
import secrets
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
import parallel_projects as p
import policy

g = p.g
t = p.t
*REFS, LEGACY = Path("live.refs").read_text().splitlines()
assert len(REFS) == 3 and LEGACY not in REFS


def generate():
    cfg = json.load(sys.stdin)
    cfg["repositories"] += ["fixture/redis", "fixture/nginx"]
    cfg["ipc_image"] = REFS[0].split(":")[1]
    cfg["projects"] = {}
    for file, label in [
        ("legacy", "original"),
        ("shop", "original"),
        ("next", "updated"),
        ("bad", "unready"),
    ]:
        target = file + ".yaml"
        if file != "shop":
            text = Path("shop.yaml").read_text().replace("original", label)
            if file == "legacy":
                head, api = text.split("  api:\n")
                text = head + "  api:\n" + api.replace(REFS[0], LEGACY, 1)
            Path(target).write_text(text)
        model = policy.model(target)
        assert {s["image"] for s in model["services"].values()} == set(REFS) | (
            {LEGACY} if file == "legacy" else set()
        )
        cfg["projects"][policy.revision(model)] = {
            "users": {"db": 70, "cache": 65528, "api": 65532, "edge": 65528},
            "secrets": {"password": "one", "pgpass": "one"},
        }
    Path("other.yaml").write_text(
        Path("inventory.yaml").read_text().replace("18080:", "18081:")
    )
    cfg["projects"][policy.revision(policy.model("other.yaml"))] = {
        "users": {"stock": 65528, "report": 65529}
    }
    print(json.dumps(cfg, indent=2))


def update(file, prior, key, outcome="ok"):
    return t.compose(
        file + ".yaml",
        "up",
        "--expect",
        prior["generation"],
        prior["revision"],
        "--request",
        key,
        outcome=outcome,
    )


def ids(file):
    return {s: r["invocation"] for s, r in p.rows(file).items()}


def invoice(method="GET"):
    client = http.client.HTTPConnection("127.0.0.1", 18080, timeout=5)
    try:
        client.request(method, "/invoices", headers={"Content-Length": "0"})
        reply = client.getresponse()
        assert reply.status == 200, reply.status
        return json.loads(reply.read())
    finally:
        client.close()


def ready(file):
    g.until(lambda: all(r["health"] == "healthy" for r in p.rows(file).values()))


def exercise():
    p.change("other", "up", "other")
    ready("other")
    independent = ids("other")
    p.change("legacy", "up", "first")
    ready("legacy")
    previous = p.ps("legacy")
    old = p.rows("legacy")
    assert invoice("POST")["value"] == 1
    assert invoice() == {"site": "original", "value": 100}
    update("shop", previous, "enable-cache")
    ready("shop")
    upgraded = p.rows("shop")
    assert old["api"]["image"] == LEGACY and upgraded["api"]["image"] == REFS[0]
    assert old["api"]["container"] != upgraded["api"]["container"]
    assert old["api"]["service_id"] == upgraded["api"]["service_id"]
    assert {s for s in old if old[s]["invocation"] != upgraded[s]["invocation"]} == {
        "api"
    }
    assert ids("other") == independent
    print("Updated only the API image to enable Redis caching.")
    before = p.ps("shop")
    initial = ids("shop")
    assert before["project_id"] != p.ps("other")["project_id"]
    endpoints = [b for r in before["items"] for b in r["bindings"]]
    assert len({b["id"] for b in endpoints}) == 6
    assert [b["port"] for b in endpoints if b["kind"] == "loopback"] == [18080]
    assert [
        b["port"]
        for r in p.rows("other").values()
        for b in r["bindings"]
        if b["kind"] == "loopback"
    ] == [18081]
    stable = {r["service"]: r["service_id"] for r in before["items"]}
    revisions = {r["service"]: r["service_revision"] for r in before["items"]}
    p.change("shop", "up", "repeat")
    assert ids("shop") == initial
    assert invoice() == {"value": 100, "site": "original", "hit": False}
    assert invoice()["hit"]
    print("Nginx to Rust API to PostgreSQL, Redis miss and hit, no-op up.")
    plan = t.read("next.yaml", "plan", "--local")["reconciliation"]
    assert plan["revision"] == before["revision"] and not plan["reserved"]
    assert {row["service"]: row["action"] for row in plan["services"]} == {
        "api": "replace",
        "edge": "reuse",
        "db": "reuse",
        "cache": "reuse",
    }
    assert ids("shop") == initial
    result = update("next", before, "modify")
    ready("next")
    changed = ids("next")
    assert {s for s in initial if initial[s] != changed[s]} == {"api"}
    fresh = p.rows("next")
    assert {s for s, r in fresh.items() if revisions[s] != r["service_revision"]} == {
        "api"
    }
    assert stable == {s: r["service_id"] for s, r in fresh.items()}
    assert update("next", before, "modify") == result
    update("shop", before, "stale", "conflict")
    assert invoice() == {"value": 100, "site": "updated", "hit": True}
    print(
        "Only API changed. Stale CAS rejected and replay returned the original receipt."
    )
    current = p.ps("next")
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(update, "bad", current, "unhealthy", "failed")
        g.until(lambda: p.ps("next")["phase"] == "updating")
        update("shop", current, "competing", "conflict")
        assert ids("other") == independent
        future.result()
    assert p.ps("next")["phase"] == "partial"
    assert ids("other") == independent
    assert all(ids("next")[s] == changed[s] for s in ("db", "cache", "edge"))
    update("next", current, "recover")
    ready("next")
    assert invoice()["value"] == 100
    assert all(ids("next")[s] == changed[s] for s in ("db", "cache", "edge"))
    assert ids("other") == independent
    print(
        "Failed API gate isolated, corrected revision served the previously committed invoice."
    )
    cache = p.rows("next")["cache"]
    t.compose("next.yaml", "restart", "cache", "--request", "dropcache")
    ready("next")
    new = p.rows("next")["cache"]
    assert (
        new["container"] == cache["container"]
        and new["instance"] != cache["instance"]
        and new["invocation"] != cache["invocation"]
    )
    assert invoice() == {"value": 100, "site": "updated", "hit": False}
    assert invoice()["hit"]
    assert ids("other") == independent
    volume = t.volumes()["shop_database"]
    p.change("next", "down", "recreate")
    p.change("next", "up", "fresh")
    ready("next")
    assert invoice()["value"] == 100 and t.volumes()["shop_database"] == volume
    assert ids("other") == independent
    assert p.ps("next")["project_id"] == before["project_id"]
    assert stable == {s: r["service_id"] for s, r in p.rows("next").items()}
    assert update("next", before, "modify") == result
    print("Cache restart preserved SQL, as did down and fresh up.")
    p.change("next", "stop", "pause")
    stopped = ids("next")
    assert all(
        not r["bindings"] and not r["live_instance"] for r in p.rows("next").values()
    )
    original = t.CREDENTIALS / "pgpass-one"
    parked = t.CREDENTIALS / "parked"
    assert not parked.exists()
    original.rename(parked)
    try:
        p.change("next", "up", "missing", "rejected")
        original.mkdir(mode=0o700)
        substitute = original / "pgpass"
        with substitute.open("xb") as out:
            out.write(b"synthetic-substitute\n")
        os.chown(substitute, 65532, 65532)
        substitute.chmod(0o400)
        original.chmod(0o555)
        try:
            p.change("next", "up", "substituted", "rejected")
            assert ids("next") == stopped and p.ps("next")["phase"] == "stopped"
        finally:
            substitute.unlink()
            original.rmdir()
    finally:
        parked.rename(original)
    p.change("next", "up", "resume")
    ready("next")
    assert ids("other") == independent and invoice()["value"] == 100
    print(
        "A missing or replaced credential blocked resume until the original was restored."
    )


def test():
    value = secrets.token_hex(32).encode()
    start = int(time.time())
    for image in [LEGACY, *REFS]:
        assert g.cli("pull", image)["digest"] == image.split("@")[1]
    print("All platform manifests verified offline.")
    t.CREDENTIALS.mkdir(mode=0o700)
    files = {}
    try:
        for name, uid, prefix in [
            ("password", 70, b""),
            ("pgpass", 65532, b"db:5432:postgres:postgres:"),
        ]:
            parent = t.CREDENTIALS / (name + "-one")
            parent.mkdir(mode=0o700)
            path = parent / name
            with path.open("xb") as f:
                f.write(prefix + value + b"\n")
            files[path] = path.stat().st_ino
            os.chown(path, uid, uid)
            path.chmod(0o400)
            parent.chmod(0o555)
        exercise()
        for surface in (p.ps("next"), t.read("next.yaml", "logs"), p.ps("other")):
            t.check(value, json.dumps(surface).encode())
    finally:
        try:
            for name in ("next", "shop", "bad", "legacy"):
                info = p.ps(name)
                if (
                    info["phase"] != "down"
                    and policy.revision(policy.model(name + ".yaml"))
                    == info["revision"]
                ):
                    p.change(name, "down", "cleanup" + name)
            if p.ps("other")["phase"] != "down":
                p.change("other", "down", "cleanup-other")
        finally:
            for path, inode in files.items():
                assert path.lstat().st_ino == inode
                path.unlink()
                path.parent.rmdir()
            t.CREDENTIALS.rmdir()
    t.check(value, (g.STATE / "ledger.db").read_bytes())
    t.check(
        value,
        g.output(
            "journalctl", "--no-pager", "--since", "@" + str(start), "-u", g.UNIT
        ).encode(),
    )
    print("Credential scan passed. The trial database remains private.")


if __name__ == "__main__":
    if sys.argv[1:] == ["generate"]:
        generate()
    else:
        p.run(test, [])
