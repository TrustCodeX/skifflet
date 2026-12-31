"""Run one phase at a time from the selected login on an isolated guest."""
import json
import os
from pathlib import Path
import subprocess
import sys

CLIENT = ["docker", "--config", str(Path.home() / ".docker-skifflet-v0350"),
          "--context", "skifflet-v0350"]
ADMIN = "/opt/skifflet-v0350/skifflet"
IMPORTS = "/etc/skifflet-v0350/imports.json"
JOBS = "/etc/skifflet-v0350/jobs.json"
ALPINE = "alpine:3.22"
ALPINE_PIN = "sha256:9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63"
BUSY_PIN = "sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a"
BUSY = "busybox@" + BUSY_PIN


def call(*args, denied=False, data=None, timeout=15):
    proc = subprocess.run(args, timeout=timeout, input=data, capture_output=True, text=True)
    assert (proc.returncode != 0) == denied, (args, proc.returncode, proc.stderr[:240])
    if denied and args[0] == "docker":
        assert "Error response from daemon" in proc.stderr, proc.stderr[:240]
    return proc.stdout.strip()


def docker(*args, **kwargs):
    return call(*CLIENT, *args, **kwargs)


def native(*args, **kwargs):
    return json.loads(call("sudo", "-n", ADMIN, *args, "--json", **kwargs))


def policy(*args, **kwargs):
    return native("policy", *args, **kwargs)


def inventory():
    items = native("images")["items"]
    assert all(i["platform"] == "linux/amd64" for i in items)
    return [i["digest"] for i in items]


def reviewed():
    assert sorted(inventory()) == sorted([ALPINE_PIN, BUSY_PIN])


def before():
    assert inventory() == []
    assert policy("validate", IMPORTS)["state"] == "valid"
    assert policy("show")["state"] == "locked"
    docker("pull", ALPINE, denied=True)
    assert policy("apply", IMPORTS)["state"] == "applied"
    accepted = policy("show")
    assert accepted["policy"]["version"] == 3
    for doc in [
        {"version": 3, "rules": [{"repository": "*", "allow_tags": True, "digest": BUSY_PIN}]},
        {"version": 3, "rules": [{"repository": "library/*", "allow_tags": False}]},
        {"version": 1, "rules": []},
    ]:
        assert policy("apply", "-", data=json.dumps(doc), denied=True)["outcome"] == "rejected"
        assert policy("show") == accepted
    for image in ["hello-world:latest", "busybox:1.37.0-musl", "busybox@" + ALPINE_PIN,
                  "example.org/team/app:1"]:
        docker("pull", image, denied=True)
    docker("create", ALPINE, "id", denied=True)
    assert inventory() == [] and not docker("ps", "-aq")
    print("Locked, invalid update, repository, tag, digest, registry and create refusals passed")


def pull():
    assert policy("apply", IMPORTS)["state"] == "applied"
    for image, pin in [(ALPINE, ALPINE_PIN), (BUSY, BUSY_PIN)]:
        assert pin in docker("pull", image, timeout=98)
        print(image, pin, flush=True)
    reviewed()
    docker("create", ALPINE, "id", denied=True)
    print("Selected manifests match. Creation is still locked.")


def after():
    reviewed()
    docker("pull", ALPINE, denied=True)
    docker("create", BUSY, "id", denied=True)
    assert not docker("ps", "-aq")
    print("Revoked import, no jobs and both reviewed revisions present")


def run():
    reviewed()
    assert call("systemctl", "is-active", "skifflet-v0350-guard.timer") == "active"
    assert policy("apply", IMPORTS, denied=True)["outcome"] == "rejected"
    docker("create", ALPINE, "id", denied=True)
    assert policy("apply", JOBS)["state"] == "applied"
    docker("pull", ALPINE, denied=True)
    docker("run", "alpine:missing-v0350", "true", denied=True)
    docker("create", "--memory", "49m", ALPINE, "true", denied=True)
    docker("create", "--cpus", "0.75", BUSY, "true", denied=True)
    assert not docker("ps", "-aq")
    assert docker("run", "--name", "calc", "--cpus", "0.25", "--memory", "32m",
                  "--pids-limit", "12", ALPINE, "sh", "-c", "echo $((17*19))", timeout=38) == "323"
    assert docker("run", "--name", "literal", BUSY, "printf", "%s|%s", "hello world", "$HOME",
                  timeout=38) == "hello world|$HOME"
    for name, cpu, mem, tasks in [("calc", 250, 32, 12), ("literal", 500, 48, 16)]:
        info, = json.loads(docker("inspect", name))
        h = info["HostConfig"]
        assert (h["NanoCpus"], h["Memory"], h["PidsLimit"]) == (cpu * 1000000, mem << 20, tasks)
        assert info["Config"]["User"] == "65532:65532" and h["ReadonlyRootfs"]
        assert h["NetworkMode"] == "none" and info["State"]["ExitCode"] == 0
        print(name, cpu, mem, tasks)
    policy("revoke")
    for name in ["calc", "literal"]:
        docker("rm", name)
    assert not docker("ps", "-aq")
    reviewed()
    print("Offline retry refusal, resource bounds, custom commands and cleanup passed")


if __name__ == "__main__":
    if not __debug__ or os.getuid() == 0:
        sys.exit("Run as the selected client with assertions enabled")
    phase = {"before": before, "pull": pull, "after": after, "run": run}[sys.argv[1]]
    unit = "skifflet-v0350" if phase is run else "skifflet-v0350-import"
    assert call("systemctl", "is-active", unit) == "active"
    assert docker("version", "--format", "{{.Client.Version}} {{.Server.Version}}") == "29.9.3 0.35.0-dev.1"
    assert policy("show")["state"] == "locked" and not docker("ps", "-aq")
    try:
        phase()
    finally:
        assert policy("revoke")["state"] == "locked"
