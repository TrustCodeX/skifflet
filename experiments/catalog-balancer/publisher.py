"""Network-isolated publisher. No request arguments or remote control channel."""

import hashlib
import json
import re
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from membership import (
    INTERFACE, SCHEMA, SCOPE, SERVICE, TTL, identifier, require, unique, validate,
)

ROOT = Path("/run/pulse-catalog/export")
CLI = "/opt/skifflet-v0380/skifflet"


def digest(text):
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def project(status, config, generation, sequence, now):
    """Export only the authorized web slot, with the engine's evidence age."""
    require(
        status["outcome"] == "ok"
        and status["version"] == [0, 2]
        and status["schema"] == "skifflet.catalog.compose/v1"
        and status["coverage"] == "authorized-projects"
    )
    start, end = status["observed_ms"], status["expires_ms"]
    require(type(start) is int and type(end) is int)
    observed = start * 1_000_000
    require((end - start) * 1_000_000 == TTL and observed <= now < end * 1_000_000)
    items = status["items"]
    require(isinstance(items, list) and 1 <= len(items) <= 6)
    require(all(row["project"] == config["project"] for row in items))
    (item,) = [row for row in items if row["service"] == "web"]
    require(
        type(item["slot"]) is int and item["slot"] == 1
        and item["phase"] == "running"
        and identifier(item["generation"], 32)
        and identifier(item["project_id"], 64)
        and identifier(item["invocation"], 32)
        and identifier(item["live_instance"], 32)
        and item["interface_ready"] is None
        and config["image"] == "fixture/http@" + item["image_digest"]
    )
    key = json.dumps([item["project_id"], "web"], separators=(",", ":"))
    require(item["service_id"] == digest(key))
    (binding,) = [b for b in item["bindings"] if b["kind"] == "loopback"]
    require(
        binding["address"] == "127.0.0.1"
        and binding["port"] == 18080
        and binding["target"] == 8080
        and binding["protocol"] == "tcp"
        and binding["id"] == digest(item["invocation"] + "-tcp-18080")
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
            "instance": item["live_instance"],
            "invocation": item["invocation"],
            "image": config["image"],
            "interface": INTERFACE,
            "binding": binding["id"],
            "address": "127.0.0.1:18080",
            "ready": ready,
        },
        config["host"],
        config["image"],
    )


def publish(config, generation, sequence):
    raw = subprocess.check_output(
        [CLI, "catalog", "--project", config["project"], "--json"],
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=3,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
    )
    require(len(raw) <= 65536)
    snapshot = project(
        json.loads(raw, object_pairs_hook=unique), config, generation, sequence, time.time_ns()
    )
    temp = ROOT / ".new"
    temp.write_text(json.dumps(snapshot, separators=(",", ":")))
    temp.chmod(0o444)
    os.replace(temp, ROOT / "snapshot.json")


def main():
    config = json.loads(
        Path("/etc/pulse-catalog/source.json").read_text(), object_pairs_hook=unique
    )
    require(config.keys() == {"host", "project", "image"})
    require(config["host"] in ("A", "B"))
    require(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", config["project"]))
    generation = time.time_ns() // 1_000_000 * 1_000_000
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
