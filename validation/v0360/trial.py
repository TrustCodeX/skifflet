"""Exercise the original CLI on a dedicated automatic-pull installation."""

import json
import os
from pathlib import Path
import subprocess
import sys

ADMIN = "/opt/skifflet-v0360/skifflet"
GRANT = "/etc/skifflet-v0360/automatic.json"
CLIENT = ["docker", "--config", str(Path.home() / ".docker-skifflet-v0360"),
          "--context", "skifflet-v0360"]
ALPINE = "alpine:3.22"
ALPINE_PIN = "sha256:9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63"
BUSY_PIN = "sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a"
BUSYBOX = "busybox@" + BUSY_PIN
PINS = sorted([ALPINE_PIN, BUSY_PIN])


def invoke(*args, denied=False, data=None, timeout=15):
    proc = subprocess.run(args, text=True, capture_output=True, timeout=timeout, input=data)
    assert (proc.returncode != 0) == denied, (args, proc.returncode, proc.stdout[:240], proc.stderr[:320])
    return proc


def docker(*args, denied=False, **kwargs):
    proc = invoke(*CLIENT, *args, denied=denied, **kwargs)
    if denied:
        assert "Error response from daemon" in proc.stderr, proc.stderr[:320]
    return proc.stdout.strip()


def native(*args, **kwargs):
    return json.loads(invoke("sudo", "-n", ADMIN, *args, "--json", **kwargs).stdout)


def policy(*args, **kwargs):
    return native("policy", *args, **kwargs)


def inventory():
    rows = native("images")["items"]
    assert all(row["platform"] == "linux/amd64" for row in rows)
    return sorted(row["digest"] for row in rows)


def inspect(name, cpu, memory, tasks):
    row, = json.loads(docker("inspect", name))
    host = row["HostConfig"]
    assert row["Config"]["User"] == "65532:65532" and host["ReadonlyRootfs"]
    assert host["NetworkMode"] == "none" and row["State"]["Status"] == "exited"
    assert row["State"]["ExitCode"] == 0
    assert (host["NanoCpus"], host["Memory"], host["PidsLimit"]) == (cpu * 1000000, memory << 20, tasks)


def before():
    assert not inventory()
    assert policy("validate", GRANT)["state"] == "valid"
    docker("run", ALPINE, "id", denied=True)
    assert policy("apply", GRANT)["state"] == "applied"
    prior = policy("show")
    doc = json.loads(json.dumps(prior["policy"]))
    doc["imports"].append(doc["imports"][0])
    assert policy("apply", "-", denied=True, data=json.dumps(doc))["outcome"] == "rejected"
    assert policy("show") == prior
    docker("run", "--pull=never", ALPINE, "true", denied=True)
    docker("pull", ALPINE, denied=True)
    for args in [
        ["alpine:other", "true"], ["busybox:latest", "true"],
        ["--memory", "49m", ALPINE, "id"], ["--cpus", "0.75", BUSYBOX, "true"],
        [ALPINE, "echo", *(["arg"] * 8)], ["-e", "FOO=1", ALPINE, "true"],
    ]:
        docker("run", *args, denied=True)
    assert not inventory() and not docker("ps", "-aq")
    print("Locked state, invalid update, never, direct pull, source, command and limit denials passed")


def cold():
    assert not inventory()
    assert policy("apply", GRANT)["state"] == "applied"
    # Neither image is present. These calls must make their own pull requests.
    result = invoke(*CLIENT, "run", "--name", "calc", "--cpus", "0.25",
                    "--memory", "32m", "--pids-limit", "12", ALPINE,
                    "sh", "-c", "echo $((17*19))", timeout=98)
    assert result.stdout.strip() == "323", result.stdout[:160]
    assert inventory() == [ALPINE_PIN]
    inspect("calc", 250, 32, 12)
    print("Cold tag run", result.stdout.strip(), ALPINE_PIN, flush=True)
    docker("rm", "calc")
    text = docker("run", "--name", "literal", BUSYBOX, "printf", "%s|%s",
                  "hello world", "$HOME", timeout=98)
    assert text == "hello world|$HOME", text
    assert inventory() == PINS
    inspect("literal", 500, 48, 16)
    print("Cold digest run", text, BUSY_PIN, flush=True)
    docker("rm", "literal")
    assert not docker("ps", "-aq")


def warm():
    assert inventory() == PINS
    docker("run", ALPINE, "id", denied=True)
    assert policy("apply", GRANT)["state"] == "applied"
    doc = policy("show")["policy"]
    doc["imports"] = []
    assert policy("apply", "-", data=json.dumps(doc))["state"] == "applied"
    for name, image in [("cachedtag", ALPINE), ("cachedpin", BUSYBOX)]:
        assert docker("run", "--name", name, image, "id", timeout=40) == "uid=65532 gid=65532"
        inspect(name, 500, 48, 16)
        docker("rm", name)
    docker("create", "--name", "held", ALPINE, "true")
    policy("revoke")
    docker("start", "held", denied=True)
    assert json.loads(docker("inspect", "held"))[0]["State"]["Status"] == "created"
    docker("rm", "held")
    assert not docker("ps", "-aq") and inventory() == PINS
    print("Both cache hits without import grants, revoked start and cleanup passed")


if __name__ == "__main__":
    if not __debug__ or os.getuid() == 0:
        sys.exit("Use the selected login with assertions enabled")
    phase = {"before": before, "cold": cold, "warm": warm}[sys.argv[1]]
    assert invoke("systemctl", "is-active", "skifflet-v0360-guard.timer").stdout.strip() == "active"
    assert docker("version", "--format", "{{.Client.Version}} {{.Server.Version}}") == "29.9.3 0.36.0-dev.1"
    assert policy("show")["state"] == "locked" and not docker("ps", "-aq")
    try:
        phase()
    finally:
        policy("revoke")
        assert policy("show")["state"] == "locked"
