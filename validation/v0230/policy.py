"""Propose a lab grant for the reviewed Redis pair and a cache-only change."""

import hashlib
import json
import subprocess
from pathlib import Path

IMAGE = "fixture/redis@sha256:1d08193a2eb9285a88374e2e6abc8b4c9f4d29297ee5d02fb29e4ab4746ce8bf"


def candidate():
    projects = {}
    for file in ("inventory.yaml", "next.yaml"):
        model = json.loads(
            subprocess.check_output(
                ["./skifflet", "compose", "-f", file, "config", "--format", "json"],
                timeout=5,
            )
        )
        assert model["name"] == "inventory"
        assert set(model["services"]) == {"cache", "queue"}
        assert all(
            s["image"] == IMAGE and not s.get("ports")
            for s in model["services"].values()
        )
        key = hashlib.sha256(
            json.dumps(model, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        projects[key] = {"users": {"cache": 65528, "queue": 65528}}
    assert len(projects) == 2
    return {
        "repositories": ["fixture/redis"],
        "require_digest": True,
        "allow_defaults": False,
        "allow_commands": False,
        "allow_terminal": False,
        "allow_private_network": True,
        "allow_oci_compose": True,
        "allow_stateful_compose": True,
        "allow_compose_mounts": True,
        "projects": projects,
    }


if __name__ == "__main__":
    base = Path("inventory.yaml").read_text()
    assert Path("next.yaml").read_text() == base.replace(
        '"--maxclients", "32"', '"--maxclients", "31"', 1
    )
    print(json.dumps(candidate(), indent=2))
