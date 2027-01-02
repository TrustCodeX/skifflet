"""Qualification assertions for an isolated, operator-approved disposable guest."""

import hashlib
import http.client
import json
import os
import sqlite3
import subprocess
import time
from pathlib import Path


def checkpoint(ctx):
    return ctx.trial / "managed.json"


def before_start(ctx):
    if ctx.initial:
        return
    prior = json.loads(checkpoint(ctx).read_bytes())
    with sqlite3.connect(f"file:{ctx.state}/ledger.db?mode=ro", uri=True) as db:
        rows = db.execute("SELECT boot,shutdown,failures FROM managed_boot").fetchall()
        ctx.log(
            "prior phases",
            db.execute(
                "SELECT p.phase,json_extract(a.progress,'$.phase'),a.resolved FROM oci_projects p JOIN oci_members m USING(generation) JOIN attempts a ON m.invocation=a.id"
            ).fetchall(),
        )
    ctx.log("prior checkpoint", len(rows), sum(r[1] for r in rows))
    assert len(rows) == 2 and all(
        row == (prior["boot"], int(prior["normal"]), 0) for row in rows
    )


def query(ctx, operation):
    p = subprocess.run(
        [ctx.sys.executable, "-IBu", ctx.__file__, "probe"],
        input=json.dumps(
            [dict(operation, _report=True), ctx.agent_uid, ctx.sock]
        ).encode(),
        capture_output=True,
        timeout=8,
        check=True,
    )
    return json.loads(p.stdout)


def check(ctx, agent=None, ctl=None):
    if agent:
        assert ctl is not None
        assert ctl.stdout.readline().strip() == "LIMITS OK"
        for n in range(2):
            s = ctl.stdout.readline().strip()
            ctx.log("agent deployment", s)
            assert s == f"STEP {n} Succeeded"
        assert ctl.wait(timeout=12) == 0
        assert agent.poll() is None
        agent.terminate()
        agent.wait(timeout=5)
        assert ctx.Registry.manifests == 2
        ctx.log("two deployments and all nine limit fields verified by control")
    assert query(ctx, {"op": "info"})["limits"] == {
        "cpu_millis": [50, 500],
        "memory_mib": [16, 64],
        "max_workloads": 2,
        "max_env": 16,
        "max_env_total_bytes": 1024,
        "max_env_entry_bytes": 256,
        "min_container_port": 1024,
    }
    prior = {} if ctx.initial else json.loads(checkpoint(ctx).read_bytes())
    index = prior.get("index", -1) + 1
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    assert boot != prior.get("boot")
    end = time.monotonic() + 36
    with sqlite3.connect(f"file:{ctx.state}/ledger.db?mode=ro", uri=True) as db:
        models = [
            json.loads(m)
            for (m,) in db.execute(
                "SELECT model FROM oci_models JOIN oci_projects USING(revision) WHERE phase!='down' ORDER BY project"
            )
        ]
        assert len(models) == 2
        catalog = query(ctx, {"op": "catalog", "project": None})
        assert sorted(i["project"] for i in catalog["items"]) == [
            m["name"] for m in models
        ]
        states = {}
        for m in models:
            while True:
                r = query(
                    ctx, {"op": "compose", "project": m, "action": {"command": "ps"}}
                )
                if r.get("phase") != "recovering" or time.monotonic() >= end:
                    break
                time.sleep(0.2)
            ctx.log("status", index, r.get("phase"), r.get("reason_code"))
            assert r["phase"] == "running" and len(r["items"]) == 1
            service = m["services"]["web"]
            item = r["items"][0]
            port = int(service["ports"][0]["published"])
            assert item["live_instance"] and item["image"] == service["image"]
            expected = [b"a-static", b"b-static"][ctx.refs.index(item["image"])]
            for path, body in [("/", expected), ("/health", b"ok")]:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                c.request("GET", path)
                reply = c.getresponse()
                assert reply.status == 200 and reply.read(32) == body
                c.close()
            states[m["name"]] = [r["generation"], r["revision"], port, item["image"]]
        if not prior:
            for key, value in [("cpus", "0.501"), ("mem_limit", "65m")]:
                denied = json.loads(json.dumps(models[0]))
                denied["services"]["web"][key] = value
                reply = query(
                    ctx,
                    {
                        "op": "compose",
                        "project": denied,
                        "action": {"command": "up", "request": "reject-limit-" + key},
                    },
                )
                assert reply["outcome"] == "denied"
            ctx.log("cpu and memory overages denied")
        if prior:
            assert states == prior["states"]
        assert len({s[2] for s in states.values()}) == 2
        assert ctx.serving() == ["a-static", "b-static"]
        assert (
            db.execute("SELECT count(*) FROM managed_claim").fetchone()[0] == index * 2
        )
        assert (
            db.execute("SELECT count(*) FROM attempts WHERE resolved=0").fetchone()[0]
            == 2
        )
        assert db.execute("SELECT sum(failures) FROM managed_boot").fetchone()[0] == 0
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    subprocess.run(
        ["systemctl", "is-active", "--quiet", "skifflet-v0380-drain"], check=True
    )
    for (owner,) in db.execute("SELECT owner FROM managed_boot"):
        before = subprocess.check_output(
            [
                "systemctl",
                "show",
                f"skifflet-{owner}.service",
                "-p",
                "Before",
                "--value",
            ],
            text=True,
        ).split()
        assert "skifflet-v0380-drain.service" in before
    ctx.log("both shutdown dependencies verified")
    if ctx.loop_checks:
        ctx.loop_checks["isolation"](ctx)
    normal = index < 2
    temp = checkpoint(ctx).with_suffix(".new")
    temp.write_text(
        json.dumps({"index": index, "boot": boot, "normal": normal, "states": states})
    )
    temp.replace(checkpoint(ctx))
    os.sync()
    ctx.log("verified", index, hashlib.sha256(boot.encode()).hexdigest()[:12])
    if normal:
        subprocess.run(["systemctl", "reboot", "--no-block"], check=True)
    elif index == 2 + int(Path("cuts").read_text()):
        ctx.log("managed-complete")
        subprocess.run(["systemctl", "poweroff", "--no-block"], check=True)
    else:
        ctx.log("cut-ready", index)
    time.sleep(100)
    raise TimeoutError("guest transition overdue")
