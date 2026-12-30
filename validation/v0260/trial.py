"""Original Docker CLI trial in a dedicated, isolated guest."""

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path("/opt/skifflet-v0260")
RUNTIME = "/run/skifflet-v0260"
HOME = RUNTIME + "-user"
DIGEST = "sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a"
IMAGE = "busybox@" + DIGEST
ALPINE = "alpine:3.22"
ALPINE_DIGEST = "sha256:9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63"
CONTEXT = "skifflet-jobs"


def docker(*args, code=0, refuse=False, stderr="", exact=False):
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
        assert r.returncode == code and r.stderr == stderr, (
            args,
            r.returncode,
            r.stderr[:180],
        )
    return r.stdout if exact else r.stdout.strip()


def native(op):
    v = json.loads(subprocess.check_output(["./skifflet", op, "--json"], timeout=8))
    assert v["outcome"] == "ok"
    return v["items"]


def pull():
    assert not Path(RUNTIME + "/execution-enabled").exists()
    assert native("images") == []
    docker("create", IMAGE, "true", refuse=True)
    docker("pull", "example.org/untrusted/tool:1", refuse=True)
    assert ALPINE_DIGEST in docker("pull", ALPINE)
    assert DIGEST in docker("pull", IMAGE)
    images = native("images")
    assert len(images) == 2
    assert {img["digest"] for img in images} == {DIGEST, ALPINE_DIGEST}
    assert all(img["platform"] == "linux/amd64" for img in images)
    print("Cold pull verified. Restore the firewall before enabling execution.")


def inspect(key):
    [v] = json.loads(docker("inspect", key))
    return v


def trial():
    assert Path(RUNTIME + "/execution-enabled").is_file()
    assert not docker("ps", "-aq") and native("ps") == []
    assert {i["digest"] for i in native("images")} == {DIGEST, ALPINE_DIGEST}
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
    docker("create", IMAGE, "echo", "x" * 257, refuse=True)
    docker("create", IMAGE, "echo", "one\ntwo", refuse=True)
    docker("create", "example.org/untrusted/tool:1", "true", refuse=True)
    docker("create", "alpine@" + DIGEST, "true", refuse=True)
    assert not docker("ps", "-aq") and native("ps") == []
    print("Rejected unauthorized requests without creating a container.")

    assert docker("run", "--name", "custom", ALPINE, "id", "-u") == "65532"
    docker("rm", "custom")
    assert docker(
        "run", "--name", "custom", ALPINE, "sh", "-c",
        "printf 'uid=%s' \"$(id -u)\"; printf 'synthetic error' >&2; exit 37",
        code=37, stderr="synthetic error", exact=True,
    ) == "uid=65532"
    assert inspect("custom")["State"]["ExitCode"] == 37
    docker("rm", "custom")
    words = ["two words", "$(id)", "*", "--literal"]
    assert docker(
        "run", "--name", "literal", IMAGE, "printf", "<%s>", *words, exact=True
    ) == "".join(f"<{w}>" for w in words)
    assert inspect("literal")["Config"]["Cmd"] == ["printf", "<%s>", *words]
    docker("rm", "literal")
    print("Custom commands, separate streams, exact argv and status 37 verified.")

    first = docker("create", "--name", "reserved", IMAGE, "echo", "skifflet")
    assert re.fullmatch("[a-f0-9]{64}", first)
    detail = inspect(first)
    assert detail["State"]["Status"] == "created" and not detail["State"]["Running"]
    assert detail["Id"] == first and detail["Name"] == "/reserved"
    assert detail["Created"] and not detail["Created"].startswith("1970")
    assert not docker("ps", "-q") and native("ps") == []
    assert docker("ps", "-aq", "--no-trunc") == first
    docker("create", "--name", "reserved", IMAGE, "true", refuse=True)
    # Revoke just this digest between creation and start. Keep the
    # execution marker installed throughout so imports stay disabled.
    marker = Path(RUNTIME) / "execution-enabled"
    approved = marker.read_text()
    assert approved == (
        f"library/alpine:3.22 {ALPINE_DIGEST}\n"
        f"library/busybox@{DIGEST} {DIGEST}\n"
    )
    def replace_grant(text):
        fresh = marker.with_name("test-grant")
        with fresh.open("x") as output:
            fresh.chmod(0o400)
            output.write(text)
        fresh.replace(marker)
    try:
        replace_grant(approved.splitlines()[0] + "\n")
        docker("start", first, refuse=True)
        assert inspect(first)["State"]["Status"] == "created" and not native("ps")
    finally:
        replace_grant(approved)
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
    assert docker("run", "--name", "message", ALPINE, "echo", "parallel") == "parallel"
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

    deadline = docker("run", "-d", "--name", "deadline", ALPINE, "sleep", "25")
    assert docker(
        "run", "--name", "bytecap", ALPINE, "sh", "-c",
        'printf "%05000d" 0', exact=True, code=1,
    ) == "0" * 4096
    docker("rm", "bytecap")
    assert docker("wait", deadline) == "137"
    assert inspect(deadline)["State"]["ExitCode"] == 137
    docker("rm", deadline)
    assert not docker("ps", "-aq") and not native("ps")
    print("Output cap, runtime deadline and final cleanup verified.")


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
        == "29.9.3 0.26.0-dev.1"
    )
    if sys.argv[1] == "pull":
        pull()
    else:
        trial()
