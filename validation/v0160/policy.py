"""Print a candidate policy for review. Never install a user-supplied project."""

import hashlib
import json
import subprocess
from pathlib import Path


def model(file):
    return json.loads(
        subprocess.check_output(
            [
                "./skifflet",
                "compose",
                "--env-file",
                "public.env",
                "-f",
                file,
                "config",
                "--format",
                "json",
            ],
            timeout=5,
        )
    )


def revision(data):
    return hashlib.sha256(
        json.dumps(
            data, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()


if __name__ == "__main__":
    db, stock = Path("refs").read_text().splitlines()
    billing = model("billing.yaml")
    other = model("inventory.yaml")
    assert all(s["image"] == db for s in billing["services"].values())
    assert all(s["image"] == stock for s in other["services"].values())
    print(
        json.dumps(
            {
                "repositories": ["fixture/billing", "fixture/inventory"],
                "require_digest": True,
                "allow_defaults": False,
                "allow_commands": False,
                "allow_terminal": False,
                "allow_private_network": True,
                "allow_loopback_publish": True,
                "allow_oci_compose": True,
                "allow_stateful_compose": True,
                "allow_compose_mounts": True,
                "ipc_image": db.split(":")[1],
                "environment": ["SITE_NAME", "QUANTITY"],
                "projects": {
                    revision(billing): {
                        "users": {"db": 70, "web": 65532},
                        "secrets": {"password": "one", "pgpass": "one"},
                    },
                    revision(other): {"users": {"stock": 65528, "report": 65529}},
                },
            },
            indent=2,
        )
    )
