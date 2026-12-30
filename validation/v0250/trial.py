"""Original Docker CLI trial in a dedicated, isolated guest."""

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path("/opt/skifflet-v0250")
RUNTIME = "/run/skifflet-v0250"
HOME = RUNTIME + "-user"
DIGEST = "sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a"
IMAGE = "busybox@" + DIGEST
CONTEXT = "skifflet-jobs"


def docker(*args, code=0, refuse=False):
    r = subprocess.run(
        [
            "setpriv",
            "--reuid=65524",
            "--regid=65524",
            "--clear-groups",
            "--no-new-privs",
            "./docker",
            "--context",
            CONTEXT,
            *args,
        ],
        env={
            "HOME": HOME,
            "PATH": "/usr/bin:/bin",
            "DOCKER_CONFIG": HOME + "/config",
            "LC_ALL": "C",
        },
        text=True,
        capture_output=True,
        timeout=105,
        check=False,
    )
    if refuse:
        assert (
            r.returncode != 0
            and not r.stdout
            and "Error response from daemon" in r.stderr
        ), (args, r.returncode, r.stderr[:180])
    else:
        assert r.returncode == code and not r.stderr, (
            args,
            r.returncode,
            r.stderr[:180],
        )
    return r.stdout.strip()


def native(op):
    v = json.loads(subprocess.check_output(["./skifflet", op, "--json"], timeout=8))
    assert v["outcome"] == "ok"
    return v["items"]


def pull():
    assert not Path(RUNTIME + "/execution-enabled").exists()
    assert native("images") == []
    docker("create", IMAGE, "true", refuse=True)
    docker("pull", "busybox:latest", refuse=True)
    docker("pull", "alpine@" + DIGEST, refuse=True)
    assert DIGEST in docker("pull", IMAGE)
    [image] = native("images")
    assert image["digest"] == DIGEST and image["platform"] == "linux/amd64"
    print("Cold pull verified. Restore the firewall before enabling execution.")


def inspect(key):
    [v] = json.loads(docker("inspect", key))
    return v


def trial():
    assert Path(RUNTIME + "/execution-enabled").is_file()
    assert not docker("ps", "-aq") and native("ps") == []
    assert native("images")[0]["digest"] == DIGEST
    docker("pull", IMAGE, refuse=True)
    for options in [
        ["--privileged"],
        ["--network", "host"],
        ["--env", "TEST=synthetic"],
        ["--user", "0"],
        ["--memory", "128m"],
        ["--cap-add", "NET_ADMIN"],
        ["--restart", "always"],
        ["-p", "8080:80"],
        ["--volume", "data:/data"],
    ]:
        docker("create", *options, IMAGE, "true", refuse=True)
    docker("create", IMAGE, "sh", "-c", "true", refuse=True)
    docker("create", "alpine@" + DIGEST, "true", refuse=True)
    assert not docker("ps", "-aq") and native("ps") == []
    print("Rejected unauthorized requests without creating a container.")

    first = docker("create", "--name", "reserved", IMAGE, "echo", "skifflet")
    assert re.fullmatch("[a-f0-9]{64}", first)
    detail = inspect(first)
    assert detail["State"]["Status"] == "created" and not detail["State"]["Running"]
    assert detail["Id"] == first and detail["Name"] == "/reserved"
    assert detail["Created"] and not detail["Created"].startswith("1970")
    assert not docker("ps", "-q") and native("ps") == []
    assert docker("ps", "-aq", "--no-trunc") == first
    docker("create", "--name", "reserved", IMAGE, "true", refuse=True)
    assert docker("start", "reserved") == "reserved"
    assert docker("wait", first) == "0"
    assert inspect("reserved")["Created"] == detail["Created"]
    docker("start", first, refuse=True)
    assert docker("rm", "reserved") == "reserved"
    second = docker("create", "--name", "reserved", IMAGE, "true")
    assert first != second and native("ps") == []
    docker("start", first, refuse=True)
    assert inspect(second)["State"]["Status"] == "created"
    docker("rm", second)
    print("Create, delayed start, wait, duplicate name and stale ID verified.")

    background = docker("run", "-d", "--name", "background", IMAGE, "sleep", "8")
    assert inspect(background)["State"]["Running"]
    [row] = native("ps")
    assert row["phase"] == "running" and row["resources"] == {
        "cpu_millis": 1000,
        "memory_mib": 64,
        "pids": 32,
    }
    cg = Path(
        "/sys/fs/cgroup/skifflet.slice",
        f"skifflet-{row['invocation']}.service",
        "workload",
    )
    assert int((cg / "memory.max").read_text()) == 64 << 20
    assert int((cg / "pids.max").read_text()) == 32
    quota, period = map(int, (cg / "cpu.max").read_text().split())
    assert quota == period
    docker("rm", background, refuse=True)
    assert docker("run", "--name", "message", IMAGE, "echo", "skifflet") == "skifflet"
    docker("create", IMAGE, "true", refuse=True)
    docker("rm", "message")
    assert docker("wait", background) == "0"
    docker("rm", background)
    print(
        "Detached run, cgroup limits, concurrent output and two-object limit verified."
    )

    assert (
        docker(
            "run",
            "--name",
            "identity",
            "--read-only",
            "--user",
            "65532:65532",
            "--memory",
            "64m",
            "--cpus",
            "1",
            "--pids-limit",
            "32",
            "--network",
            "none",
            IMAGE,
            "id",
            "-u",
        )
        == "65532"
    )
    detail = inspect("identity")
    assert (
        detail["HostConfig"]["ReadonlyRootfs"]
        and detail["HostConfig"]["NetworkMode"] == "none"
    )
    docker("rm", "identity")
    assert docker("run", "--name", "nonzero", IMAGE, "false", code=1) == ""
    assert inspect("nonzero")["State"]["ExitCode"] == 1
    docker("rm", "nonzero")
    assert not docker("ps", "-aq") and not native("ps")
    print("Foreground output, UID, nonzero exit and teardown verified.")


if __name__ == "__main__":
    if not __debug__ or os.getuid() != 0 or sys.argv[1:] not in [["pull"], ["run"]]:
        raise SystemExit("Run as lab operator with pull or run")
    os.chdir(ROOT)
    subprocess.run(["systemd-detect-virt", "--quiet", "--vm"], check=True)
    assert not Path("/run/docker.sock").exists()
    assert (
        hashlib.sha256(Path("docker").read_bytes()).hexdigest()
        == "be24a4c6ba82b1db4f53bc34adc778bbeae12ab3b5bdaeab7d15846c0e5976bc"
    )
    assert (
        docker("version", "--format", "{{.Client.Version}} {{.Server.Version}}")
        == "29.9.3 0.25.0-dev.1"
    )
    if sys.argv[1] == "pull":
        pull()
    else:
        trial()
