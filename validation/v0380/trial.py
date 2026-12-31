"""Exercise the original CLI on a dedicated offline image management installation."""

import json
import os
from pathlib import Path
import subprocess
import sys

ADMIN = "/opt/skifflet-v0380/skifflet"
GRANT = "/etc/skifflet-v0380/local.json"
CLIENT = ["docker", "--config", str(Path.home() / ".docker-skifflet-v0380"),
          "--context", "skifflet-v0380"]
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


ALIAS = "alpine:local"
DANGLING = "alpine@" + OLD_PIN


def image(source):
    row, = json.loads(docker("image", "inspect", source))
    assert row["Os"] == "linux" and row["Architecture"] == "amd64"
    assert row["Id"].startswith("sha256:") and row["Size"] > 0
    assert row["RootFS"]["Type"] == "layers" and row["RootFS"]["Layers"]
    assert "Env" not in row.get("Config", {})
    return row


def before():
    assert inventory() == PINS
    assert policy("validate", GRANT)["state"] == "valid"
    print(docker("images"))
    alpine, old, busy = image(ALPINE), image(DANGLING), image(BUSYBOX)
    assert old["RepoTags"] == []
    assert alpine["RepoTags"] == [ALPINE]
    assert alpine["RepoDigests"] == ["alpine@" + ALPINE_PIN]
    assert busy["Descriptor"]["digest"] == BUSY_PIN
    assert old["Descriptor"]["digest"] == OLD_PIN
    ids = {item["Id"][7:19] for item in (alpine, old, busy)}
    assert len(ids) == 3 and set(docker("images", "-aq").splitlines()) == ids
    assert image(alpine["Id"]) == alpine == image(alpine["Id"][7:19])
    docker("image", "inspect", "alpine:absent", denied=True)
    docker("tag", ALPINE, ALIAS, denied=True)
    docker("rmi", BUSYBOX, denied=True)
    docker("image", "prune", "-f", denied=True)
    assert policy("apply", GRANT)["state"] == "applied"
    doc = policy("show")["policy"]
    doc["trusted_repositories"] = ["library/alpine"]
    assert policy("apply", "-", data=json.dumps(doc), denied=True)["outcome"] == "rejected"
    docker("pull", ALPINE, denied=True)
    docker("tag", ALPINE, "busybox:local", denied=True)
    docker("tag", ALPINE, "other.invalid/test:latest", denied=True)
    docker("rmi", "-f", BUSYBOX, denied=True)
    docker("image", "prune", "-af", denied=True)
    assert inventory() == PINS
    docker("tag", ALPINE, ALIAS)
    docker("tag", alpine["Id"][7:19], ALIAS)
    docker("tag", DANGLING, ALIAS, denied=True)
    assert image(ALIAS)["Id"] == alpine["Id"]
    assert sorted(image(ALPINE)["RepoTags"]) == sorted([ALPINE, ALIAS])
    docker("rmi", alpine["Id"], denied=True)
    doc["trusted_repositories"] = []
    doc["manage_images"] = False
    assert policy("apply", "-", data=json.dumps(doc))["state"] == "applied"
    docker("rmi", ALIAS, denied=True)
    docker("image", "prune", "-f", denied=True)
    print("Read access, independent grants, alias identity and mutation denials passed")


def lifecycle():
    assert inventory() == PINS
    assert image(ALIAS)["Id"] == image(ALPINE)["Id"]
    assert policy("apply", GRANT)["state"] == "applied"
    docker("create", "--name", "held", ALIAS, "true")
    docker("rmi", ALIAS, denied=True)
    assert docker("run", "--name", "done", BUSYBOX, "id", timeout=40) == "uid=65532 gid=65532"
    inspect("done", 500, 48, 16)
    docker("rmi", BUSYBOX, denied=True)
    docker("rmi", image(BUSYBOX)["Id"], denied=True)
    assert image(ALIAS)["Containers"] == image(BUSYBOX)["Containers"] == 1
    old = image(DANGLING)
    result = docker("image", "prune", "-f")
    print(result)
    assert old["Id"] in result
    assert inventory() == sorted([ALPINE_PIN, BUSY_PIN])
    docker("image", "inspect", old["Id"], denied=True)
    assert old["Id"] not in docker("image", "prune", "-f")
    docker("start", "held")
    docker("rm", "done")
    print(docker("rmi", BUSYBOX))
    assert inventory() == [ALPINE_PIN]
    docker("image", "inspect", BUSYBOX, denied=True)
    inspect("held", 500, 48, 16)
    docker("rm", "held")
    print(docker("rmi", ALIAS))
    assert image(ALPINE)["RepoTags"] == [ALPINE]
    docker("image", "inspect", ALIAS, denied=True)
    docker("run", "--pull=never", ALIAS, "id", denied=True)
    assert not docker("ps", "-aq")
    print("Retained created and exited references, prune, full deletion and untag passed")


def after():
    assert inventory() == [ALPINE_PIN] and image(ALPINE)["RepoTags"] == [ALPINE]
    assert docker("images", "-aq") == image(ALPINE)["Id"][7:19]
    docker("image", "inspect", DANGLING, denied=True)
    docker("image", "inspect", BUSYBOX, denied=True)
    docker("rmi", ALPINE, denied=True)
    assert not docker("ps", "-aq")
    print("Retirement persisted and mutation authority revoked")


if __name__ == "__main__":
    if not __debug__ or os.getuid() == 0:
        sys.exit("Use the selected login with assertions enabled")
    phase = {"before": before, "lifecycle": lifecycle, "after": after}[sys.argv[1]]
    assert invoke("systemctl", "is-active", "skifflet-v0380-guard.timer").stdout.strip() == "active"
    assert docker("version", "--format", "{{.Client.Version}} {{.Server.Version}}") == "29.9.3 0.38.0-dev.1"
    assert policy("show")["state"] == "locked" and not docker("ps", "-aq")
    try:
        phase()
    finally:
        policy("revoke")
        assert policy("show")["state"] == "locked"
