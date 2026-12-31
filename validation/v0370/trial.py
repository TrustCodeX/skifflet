"""Exercise the original CLI on a dedicated automatic-pull installation."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time

ADMIN = "/opt/skifflet-v0370/skifflet"
GRANT = "/etc/skifflet-v0370/automatic.json"
CLIENT = ["docker", "--config", str(Path.home() / ".docker-skifflet-v0370"),
          "--context", "skifflet-v0370"]
ALPINE = "alpine:3.22"
ALPINE_PIN = "sha256:9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63"
BUSY_PIN = "sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a"
BUSYBOX = "busybox:1.37.0-musl"
OLD = "alpine:3.21"
OLD_PIN = "sha256:2d8a11041a92082ba21e364dec73559ce44f1de69b60fa68315f6d3774e59117"
PINS = sorted([ALPINE_PIN, OLD_PIN, BUSY_PIN])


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
    doc["trusted_repositories"].append("*")
    assert policy("apply", "-", denied=True, data=json.dumps(doc))["outcome"] == "rejected"
    assert policy("show") == prior
    docker("run", "--pull=never", ALPINE, "true", denied=True)
    docker("pull", "hello-world:latest", denied=True)
    docker("pull", "alpine@" + ALPINE_PIN, denied=True)
    for args in [
        ["hello-world:latest", "true"],
        ["--memory", "49m", ALPINE, "id"], ["--cpus", "0.75", BUSYBOX, "true"],
        [ALPINE, "echo", *(["arg"] * 8)], ["-e", "FOO=1", ALPINE, "true"],
    ]:
        docker("run", *args, denied=True)
    assert not inventory() and not docker("ps", "-aq")
    print("Locked state, invalid update, never, untrusted source, command and limit denials passed")


def binding(image):
    row, = [r for r in native("images")["items"] if "library/" + image in r["tags"]]
    return row["digest"]


def cold():
    assert not inventory()
    assert policy("apply", GRANT)["state"] == "applied"
    text = docker("run", "--name", "literal", BUSYBOX, "printf", "%s|%s",
                  "hello world", "$HOME", timeout=98)
    assert text == "hello world|$HOME", text
    assert inventory() == [BUSY_PIN]
    inspect("literal", 500, 48, 16)
    print("Cold run", text, BUSY_PIN)
    docker("rm", "literal")

    print("Explicit pull", docker("pull", OLD, timeout=98))
    assert binding(OLD) == OLD_PIN
    policy("revoke")
    invoke("sudo", "-n", "python3", "-I", str(Path(__file__).with_name("seed.py")))
    assert binding(ALPINE) == OLD_PIN
    assert policy("apply", GRANT)["state"] == "applied"
    docker("create", "--name", "previous", ALPINE, "sh", "-c",
           "grep -q '^3[.]21[.]' /etc/alpine-release")
    version = docker("run", "--pull=always", "--name", "fresh", "--cpus", "0.25",
                     "--memory", "32m", "--pids-limit", "12", ALPINE,
                     "cat", "/etc/alpine-release", timeout=98)
    assert version.startswith("3.22."), version
    assert inventory() == PINS and binding(ALPINE) == ALPINE_PIN
    inspect("fresh", 250, 32, 12)
    print("Refreshed", version, OLD_PIN, "->", ALPINE_PIN)
    docker("rm", "fresh")
    print("Same digest", docker("pull", ALPINE, timeout=98))
    assert inventory() == PINS and binding(ALPINE) == ALPINE_PIN
    docker("start", "previous")
    for _ in range(80):
        if json.loads(docker("inspect", "previous"))[0]["State"]["Status"] == "exited":
            break
        time.sleep(0.1)
    inspect("previous", 500, 48, 16)
    docker("rm", "previous")
    print("Existing object still executed Alpine 3.21")
    assert not docker("ps", "-aq")


def warm():
    assert inventory() == PINS and binding(ALPINE) == ALPINE_PIN
    docker("run", ALPINE, "id", denied=True)
    assert policy("apply", GRANT)["state"] == "applied"
    doc = policy("show")["policy"]
    doc["trusted_repositories"] = []
    assert policy("apply", "-", data=json.dumps(doc))["state"] == "applied"
    docker("pull", ALPINE, denied=True)
    docker("run", "--pull=always", ALPINE, "true", denied=True)
    assert not docker("ps", "-aq") and binding(ALPINE) == ALPINE_PIN
    for name, image in [("cachedtag", ALPINE), ("cachedbusy", BUSYBOX)]:
        assert docker("run", "--name", name, image, "id", timeout=40) == "uid=65532 gid=65532"
        inspect(name, 500, 48, 16)
        docker("rm", name)
    docker("create", "--name", "held", ALPINE, "true")
    policy("revoke")
    docker("start", "held", denied=True)
    assert json.loads(docker("inspect", "held"))[0]["State"]["Status"] == "created"
    docker("rm", "held")
    assert not docker("ps", "-aq") and inventory() == PINS
    print("Denied refresh preserved binding, both offline cache hits and revoked start passed")


if __name__ == "__main__":
    if not __debug__ or os.getuid() == 0:
        sys.exit("Use the selected login with assertions enabled")
    phase = {"before": before, "cold": cold, "warm": warm}[sys.argv[1]]
    assert invoke("systemctl", "is-active", "skifflet-v0370-guard.timer").stdout.strip() == "active"
    assert docker("version", "--format", "{{.Client.Version}} {{.Server.Version}}") == "29.9.3 0.37.0-dev.1"
    assert policy("show")["state"] == "locked" and not docker("ps", "-aq")
    try:
        phase()
    finally:
        policy("revoke")
        assert policy("show")["state"] == "locked"
