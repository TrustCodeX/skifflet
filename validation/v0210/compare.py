"""Compare private v0.21 shop reports locally. Never display native configuration."""

import copy
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from policy import HASHES

MODEL_SHA256 = "a0e2895ddade962648dbd9d790c955e28490fc7360f881539951669a56685af1"
ALL = ["api", "cache", "db", "edge"]
LOOPBACK = ["127.0.0.1:18080"]


def require(condition, field):
    if not condition:
        raise ValueError(field)


def normalize(config):
    model = copy.deepcopy(config)
    for net in model["networks"].values():
        require(net["internal"] is True, "network isolation")
        net.setdefault("driver", "bridge")
    for name, spec in model["secrets"].items():
        spec.setdefault("name", "shop_" + name)
    for service in model["services"].values():
        mem = service["mem_limit"]
        service["mem_limit"] = int(mem[:-1]) << 20 if mem.endswith("m") else int(mem)
        service["cpus"] = float(service["cpus"])
        for v in service.get("volumes", []):
            if v["type"] == "tmpfs":
                v["tmpfs"]["size"] = int(v["tmpfs"]["size"])
        if "secrets" in service:
            service["secrets"] = [
                {"source": s, "target": "/run/secrets/" + s}
                if isinstance(s, str)
                else s
                for s in service["secrets"]
            ]
    return model


def check(report):
    require(report["sha256"] == HASHES, "fixture")
    require(report["held"] is True, "dependency gate")
    first = normalize(report["config"]["shop.yaml"])
    second = normalize(report["config"]["next.yaml"])
    expected = copy.deepcopy(first)
    api = expected["services"]["api"]
    require(api["environment"] == {"SITE_NAME": "original"}, "initial site")
    api["environment"]["SITE_NAME"] = "updated"
    require(expected == second, "API-only update")
    events = report["events"]
    require(
        [e["op"] for e in events]
        == ["up", "repeat", "update", "restart", "down", "fresh", "down"],
        "event order",
    )
    controls = {
        n: [u, 1, (256 if n == "db" else 96) << 20, 64]
        for n, u in zip(ALL, [65532, 65528, 70, 65528], strict=True)
    }

    def read(hit, site="updated"):
        return {"hit": hit, "value": 100, "site": site}

    original = read(True, "original")
    samples = {
        "up": (
            ALL,
            ALL,
            [
                {"site": "original", "hit": False, "value": 1},
                read(False, "original"),
                original,
            ],
        ),
        "repeat": ([], [], [original]),
        "update": (["api"], ["api"], [read(True)]),
        "restart": ([], ["cache"], [read(False), read(True)]),
        "fresh": (ALL, ALL, [read(False)]),
    }
    ports = events[0]["bindings"]
    require(ports in ([], LOOPBACK), "publication")
    volumes = []
    for event in events:
        label = event["op"]
        if label == "down":
            require(event["idle"] is True and event["volumes"] >= 1, "teardown")
            volumes.append(event["volumes"])
            continue
        containers, instances, invoices = samples[label]
        require(event["controls"] == controls, "identity or limits")
        require(
            event["db_denied"] is True and event["connect_errno"] in (101, 113),
            "database exposure",
        )
        require(event["bindings"] == ports, "binding drift")
        require(
            event["container"] == containers and event["instance"] == instances,
            label + " identity",
        )
        require(event["invoices"] == invoices, label + " invoice")
    return first, ports, volumes


def compare(candidate, reference):
    require(
        (candidate["engine"], reference["engine"]) == ("skifflet", "docker"),
        "engine order",
    )
    a, ap, av = check(candidate)
    b, bp, bv = check(reference)
    require(a == b, "resolved settings")
    encoded = json.dumps(a, sort_keys=True, separators=(",", ":")).encode()
    require(
        hashlib.sha256(encoded).hexdigest() == MODEL_SHA256, "reviewed shop settings"
    )
    require(ap == LOOPBACK, "candidate publication")
    return {
        "shop_behavior": "verified",
        "loopback": "verified" if ap == bp else "partial",
        "skifflet_bindings": ap,
        "docker_bindings": bp,
        "skifflet_volume_counts": av,
        "docker_volume_counts": bv,
        "retained_inventory": "verified" if av == bv else "partial",
    }


if __name__ == "__main__":
    print(
        json.dumps(
            compare(*(json.loads(Path(p).read_bytes()) for p in sys.argv[1:])), indent=2
        )
    )
