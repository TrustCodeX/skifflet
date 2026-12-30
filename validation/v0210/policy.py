"""Generate a candidate operator policy from the two reviewed shop revisions."""

import hashlib
import json
import subprocess
from pathlib import Path

HASHES = {
    "shop.yaml": "5c4bc833a1548cccae2222316c0e4955771a75e2b0a7db4a9650295ac22b14ac",
    "next.yaml": "b6c56516e7aa0b346d7734a771c53cba9043e94fc07b7d00ecdea68847488b71",
}


def check_inputs():
    actual = {f: hashlib.sha256(Path(f).read_bytes()).hexdigest() for f in HASHES}
    if actual != HASHES or Path(".env").exists():
        raise ValueError("use only the two reviewed shop files and no .env")
    return actual


def policy():
    check_inputs()
    images = Path("refs").read_text().splitlines()
    projects = {}
    for file in HASHES:
        model = json.loads(
            subprocess.check_output(
                ["./skifflet", "compose", "-f", file, "config", "--format", "json"],
                timeout=10,
            )
        )
        assert {s["image"] for s in model["services"].values()} == set(images)
        revision = hashlib.sha256(
            json.dumps(
                model, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ).encode()
        ).hexdigest()
        projects[revision] = {
            "users": {"db": 70, "cache": 65528, "api": 65532, "edge": 65528},
            "secrets": {"password": "one", "pgpass": "one"},
        }
    assert len(projects) == 2 and images[0].startswith("fixture/billing@sha256:")
    return {
        "repositories": ["fixture/billing", "fixture/redis", "fixture/nginx"],
        "require_digest": True,
        "allow_defaults": False,
        "allow_commands": False,
        "allow_terminal": False,
        "allow_private_network": True,
        "allow_loopback_publish": True,
        "allow_oci_compose": True,
        "allow_stateful_compose": True,
        "allow_compose_mounts": True,
        "ipc_image": images[0].split(":")[1],
        "environment": ["SITE_NAME"],
        "projects": projects,
    }


if __name__ == "__main__":
    print(json.dumps(policy(), indent=2))
