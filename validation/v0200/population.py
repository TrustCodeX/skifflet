"""Stop an instrumented controller before a seeded volume can be published."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
import interruption
import parallel_projects as p
import policy
import storage

g = p.g


def generate():
    cfg = json.load(sys.stdin)
    # Only exhaust the 1 MiB private tmpfs. Never fill the host filesystem.
    script = (
        "/bin/busybox yes x | /bin/busybox head -c 1048576 >/scratch/block; "
        "if /bin/busybox dd if=/inventory of=/scratch/extra bs=1 count=1 2>/records/error; then exit 20; fi; "
        "echo full >/records/checked; exec /bin/busybox sleep 180"
    )
    for uid, file in [(65528, "space"), (65529, "foreign")]:
        path = Path(file + ".yaml")
        path.write_text(
            storage.model("space", script, False)
            .replace(":ro,nocopy", ":nocopy")
            .replace("    read_only:", f'    user: "{uid}:{uid}"\n    read_only:')
            .replace(
                "volumes:\n  records: {}",
                """      - type: tmpfs
        target: /scratch
        tmpfs: {size: 1048576}
volumes:
  records: {}""",
            )
        )
        cfg["projects"][policy.revision(policy.model(str(path)))] = {
            "users": {"app": uid}
        }
    print(json.dumps(cfg, indent=2))


def exercise():
    assert not p.t.volumes() and not storage.LOG.exists()
    interruption.crash("seed", ["alpha.yaml", "up"])
    report = g.cli("volume", "ls")
    assert report["items"] == [] and len(report["quarantined"]) == 1
    row = report["quarantined"][0]
    assert row["name"] == "alpha_records"
    assert not p.rows("alpha") and not storage.LOG.exists()
    g.cli("volume", "rm", row["name"], "--id", row["id"], outcome="conflict")
    p.t.compose("alpha.yaml", "up", "--request", "seed", outcome="rejected")
    assert g.cli("volume", "ls") == report and not storage.LOG.exists()
    print("Interrupted population quarantined before launch. No adoption or deletion.")
    p.change("space", "up", "independent")
    vid = p.t.volumes()["space_records"]
    marker = g.STATE / "volumes" / vid / "checked"
    g.until(lambda: marker.exists() and marker.read_bytes() == b"full\n")
    p.change("space", "down", "retire")
    p.change("foreign", "up", "mismatch", "rejected")
    assert p.t.volumes() == {"space_records": vid}
    assert marker.stat().st_uid == 65528 and marker.read_bytes() == b"full\n"
    error = marker.with_name("error")
    assert b"No space left on device" in error.read_bytes()
    error.unlink()
    marker.unlink()
    assert g.cli("volume", "rm", "space_records", "--id", vid)["removed"]
    assert g.cli("volume", "ls") == report
    print(
        "The independent tmpfs filled at 1 MiB. A different UID could not take the volume."
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["generate"]:
        generate()
    else:
        p.run(exercise, ["space", "alpha"])
