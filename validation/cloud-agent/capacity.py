"""Additional assertions for the ADR 0094 guest. Called by guest.py."""

import json
import sqlite3
import time


def qualify(ctx, ctl, agent, template, cat):
    refs, state = ctx.refs, ctx.state
    log, api, serving = ctx.log, ctx.api, ctx.serving
    digests = [ref.split(":")[-1] for ref in refs]
    assert len(set(digests)) == len(refs) == 10
    db = sqlite3.connect(f"file:{state}/ledger.db?mode=ro", uri=True, isolation_level=None)

    def inventory():
        roots = {p.name[4:] for p in (state / "images").glob("oci-*")}
        assert roots <= set(digests) and len(roots) <= 7
        assert not list((state / "images").glob(".retired-*"))
        return roots

    def attempts():
        return db.execute("SELECT count(*) FROM attempts").fetchone()[0]

    for step, label in enumerate("abcdefghiji"):
        line = ctl.stdout.readline().strip()
        log("step", step, line[:90], agent.poll())
        assert line == f"STEP {step} Succeeded"
        for _ in range(40):
            if serving() == [label + "-static"]:
                break
            time.sleep(0.1)
        assert serving() == [label + "-static"] and api(cat) == 11
        roots = inventory()
        assert len(roots) == min(step + 1, 7)
        if step < 10:
            assert set(digests[max(0, step - 3):step + 1]) <= roots
        log("resident", len(roots), label, ctx.Registry.manifests)
    assert ctl.wait(timeout=15) == 0
    assert ctx.Registry.manifests == 10 and attempts() == 11
    agent.terminate()
    agent.wait(timeout=5)

    # Separate probes under the delegated UID use the same admitted model.
    used = {int(row[0]) for row in db.execute(
        """SELECT json_extract(model,'$.services.web.ports[0].published')
           FROM oci_models JOIN oci_projects USING(revision) WHERE phase!='down'"""
    )}
    assert len(used) == 1
    projects = []
    for i, port in enumerate(sorted(set(range(20000, 20004)) - used)):
        name = "tcc-" + str(i + 2) * 32
        model = json.loads(json.dumps(template).replace(template["name"], name))
        web = model["services"]["web"]
        web["image"] = refs[3] if i == 2 else refs[9]
        web["ports"][0]["published"] = str(port)
        projects.append(model)

    def change(i, command):
        request = dict(op="compose", project=projects[i],
                       action=dict(command=command, request=f"slot-{i}-{command}"))
        for _ in range(30):
            result = api(request)
            if result != 8:
                return result
            time.sleep(0.2)
        raise TimeoutError(command)

    assert change(0, "up") == change(1, "up") == 7
    assert serving() == ["i-static", "j-static", "j-static"] and api(cat) == 13
    before = attempts()
    assert change(2, "up") == 6 and attempts() == before
    log("capacity", before, "fourth refused")
    assert change(0, "down") == 7 and api(cat) == 12
    assert change(2, "up") == 7 and attempts() == before + 1
    assert change(2, "up") == 7 and attempts() == before + 1
    assert serving() == ["d-static", "i-static", "j-static"] and api(cat) == 13
    log("slot reused and replayed")

    # D is the oldest resident. An active D must force collection to skip
    # it and retire E when the previously reclaimed A is requested again.
    assert inventory() == set(digests[3:])
    for _ in range(30):
        result = api({"op": "pull", "image": refs[0]})
        if result == 7:
            break
        assert result in (6, 8)
        time.sleep(0.2)
    assert result == 7 and ctx.Registry.manifests == 11
    assert inventory() == set(digests[3:]) - {digests[4]} | {digests[0]}
    assert serving() == ["d-static", "i-static", "j-static"] and api(cat) == 13
    assert attempts() == before + 1
    log("active D retained, E collected, A restored")
    db.close()
    log("capacity passed")
    time.sleep(180)
