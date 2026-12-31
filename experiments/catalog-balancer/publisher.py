"""Network-isolated publisher. No request arguments or remote control channel."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from membership import INTERFACE, SCHEMA, SCOPE, SERVICE, require, validate

ROOT = Path("/run/pulse-catalog/export")
CLI = "/opt/skifflet-v0380/skifflet"


def project(status, config, generation, sequence, observed):
    require(
        status["outcome"] == "ok"
        and status["version"] == [0, 2]
        and status["project"] == config["project"]
        and status["phase"] == "running"
    )
    (item,) = status["items"]
    require(
        item["service"] == "web"
        and item["phase"] == "running"
        and item["live_instance"] == item["instance"]
        and item["image"] == config["image"]
    )
    (binding,) = [b for b in item["bindings"] if b["kind"] == "loopback"]
    require(
        binding["address"] == "127.0.0.1"
        and binding["port"] == 18080
        and binding["target"] == 8080
        and binding["protocol"] == "tcp"
        and item["published"] == "127.0.0.1:18080"
    )
    ready = {"healthy": True, "unhealthy": False}.get(item["health"])
    return validate(
        {
            "schema": SCHEMA,
            "scope": list(SCOPE),
            "host": config["host"],
            "kind": "snapshot",
            "coverage": "complete",
            "generation": generation,
            "sequence": sequence,
            "observed": observed,
            "service": SERVICE,
            "revision": item["service_revision"],
            "instance": item["instance"],
            "invocation": item["invocation"],
            "image": item["image"],
            "interface": INTERFACE,
            "binding": binding["id"],
            "address": item["published"],
            "ready": ready,
        },
        config["host"],
        config["image"],
    )


def publish(config, generation, sequence):
    observed = time.time_ns()
    raw = subprocess.check_output(
        [CLI, "compose", "-f", config["compose"], "ps", "--json"],
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=3,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
    )
    require(len(raw) <= 65536)
    snapshot = project(json.loads(raw), config, generation, sequence, observed)
    temp = ROOT / ".new"
    temp.write_text(json.dumps(snapshot, separators=(",", ":")))
    temp.chmod(0o444)
    os.replace(temp, ROOT / "snapshot.json")


def main():
    config = json.loads(Path("/etc/pulse-catalog/source.json").read_text())
    require(Path(config["compose"]).is_absolute())
    generation = time.time_ns()
    sequence = 0
    ROOT.mkdir(mode=0o755, exist_ok=True)
    ROOT.chmod(0o755)
    while True:
        sequence += 1
        try:
            publish(config, generation, sequence)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            (ROOT / "snapshot.json").unlink(missing_ok=True)
            print("Catalog observation unavailable", flush=True)
        time.sleep(4)


if __name__ == "__main__":
    main()
