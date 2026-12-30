"""Generate reviewed ADR 0055 models from the offline inventory fixture."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
import policy


def variants():
    base = Path("inventory.yaml").read_text()
    image = Path("refs").read_text().splitlines()[1]
    gate = f"""  migrate:
    image: "{image}"
    pull_policy: never
    entrypoint: ["/bin/busybox"]
    command: ["sleep", "9"]
    healthcheck:
      disable: true
    read_only: true
    networks: [private]
"""
    east = base.replace("warehouse", "east").replace("  stock:", gate + "  stock:", 1)
    east = east.replace(
        "    depends_on:",
        """    depends_on:
      migrate:
        condition: service_completed_successfully""",
    )
    yield "east", east
    yield (
        "broken",
        east.replace("east", "broken").replace('["sleep", "9"]', '["false"]'),
    )
    yield "collision", base.replace("warehouse", "collision")
    west = base.replace("warehouse", "west").replace(
        '    ports: ["127.0.0.1:18080:8080"]\n', ""
    )
    yield "west", west
    yield "third", west.replace("west", "third")
    yield "cycle", west.replace("  stock:\n", "  stock:\n    depends_on: [report]\n", 1)


def generate(config):
    for name, data in variants():
        file = name + ".yaml"
        Path(file).write_text(data)
        if name == "cycle":
            continue
        model = policy.model(file)
        config["projects"][policy.revision(model)] = {
            "users": {
                key: 65529 if key == "report" else 65528 for key in model["services"]
            }
        }
    return config


if __name__ == "__main__":
    print(json.dumps(generate(json.load(sys.stdin)), indent=2))
