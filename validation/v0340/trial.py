"""Exercise a fresh locked preview as the selected login with operator sudo."""

import json
import os
import subprocess
from pathlib import Path

ADMIN = "/opt/skifflet-v0340/skifflet"
CONFIG = Path.home() / ".docker-skifflet-v0340"
CLIENT = ["docker", "--config", str(CONFIG), "--context", "skifflet-v0340"]
ALPINE = "alpine:3.22"
PIN = "sha256:8f4d8ec8d5b2dfa4e337d6d8daf296a1f71203635ba2a1986873e3f617ec8391"
PYTHON = "python@" + PIN
RULE = dict(repository="library/alpine", command="any", max_args=8,
            max_argv_bytes=256, limits=dict(cpu_millis=500, memory_mib=48, pids=16))
DEMO = "/etc/skifflet-v0340/demo.json"


def call(*args, data=None, denied=False):
    proc = subprocess.run(args, text=True, input=data, capture_output=True, timeout=35)
    assert (proc.returncode != 0) == denied, (args, proc.returncode, proc.stderr, proc.stdout[:250])
    return proc.stdout.strip()


def docker(*args, **kwargs):
    return call(*CLIENT, *args, **kwargs)


def policy(*args, **kwargs):
    return json.loads(call("sudo", "-n", ADMIN, "policy", *args, "--json", **kwargs))


def apply(*rules, action="apply", denied=False):
    result = policy(action, "-", data=json.dumps(dict(version=2, rules=rules)), denied=denied)
    assert result["outcome"] == ("rejected" if denied else "ok"), result
    return result


def inspect(name, cpu, memory, pids):
    info = json.loads(docker("inspect", name))[0]
    host = info["HostConfig"]
    assert host["Memory"] == memory << 20 and host["NanoCpus"] == cpu * 1_000_000
    assert host["PidsLimit"] == pids and host["ReadonlyRootfs"]
    assert host["NetworkMode"] == "none" and info["Config"]["User"] == "65532:65532"
    return info["State"]["Status"]


def refused(*args):
    docker("create", "--name", "refused", *args, denied=True)
    assert not docker("ps", "-aq"), args


def live_limits():
    with subprocess.Popen([*CLIENT, "run", "--name", "sized", "--cpus", "0.25",
                           "--memory", "32m", "--pids-limit", "12", ALPINE,
                           "sh", "-c", "echo bounded; sleep 4"],
                          stdout=subprocess.PIPE, text=True) as proc:
        measured = call("sudo", "-n", "python3", "-I", Path(__file__).with_name("measure.py")).splitlines()
        output = proc.communicate(timeout=25)[0]
        assert proc.returncode == 0 and output.strip() == "bounded"
    assert measured == ["25000 100000", "33554432", "12"], measured
    print("cgroup v2", measured)
    assert inspect("sized", 250, 32, 12) == "exited"
    docker("rm", "sized")


def preflight():
    assert os.geteuid() != 0
    assert call("systemctl", "is-active", "skifflet-v0340-guard.timer") == "active"
    assert docker("version", "--format", "{{.Client.Version}} {{.Server.Version}}") == "29.9.3 0.34.0-dev.1"
    assert not docker("ps", "-aq")
    assert policy("show")["state"] == "locked"


def trial():
    apply(RULE, action="validate")
    refused(ALPINE, "id")
    apply(RULE)
    current = policy("show")
    for invalid in [dict(repository="library/other"), dict(digest="sha256:" + "0" * 64),
                    dict(max_args=40), dict(limits=dict(RULE["limits"], pids=33))]:
        apply(RULE, dict(RULE, **invalid), denied=True)
        assert policy("show") == current
    print("Locked start, validation and atomic rejection passed")
    for attempt in [
        [PYTHON, "python3", "-V"], ["--memory", "49m", ALPINE, "id"],
        ["--cpus", "0.501", ALPINE, "id"], ["--pids-limit", "17", ALPINE, "id"],
        [ALPINE, "echo", *["ok"] * 8], [ALPINE, "echo", "x" * 250],
        ["-e", "MODE=sample", ALPINE, "id"],
    ]:
        refused(*attempt)
    print("Repository, argument, environment and resource denials passed")
    assert docker("run", "--name", "calc", ALPINE, "sh", "-c", "echo $((1250+3499+751))") == "5500"
    assert inspect("calc", 500, 48, 16) == "exited"
    docker("rm", "calc")
    live_limits()
    print("Shell, inherited limits, live cgroup and Docker inspect passed")
    alternate = dict(RULE, limits=dict(cpu_millis=750, memory_mib=24, pids=8))
    apply(RULE, alternate)
    refused("--cpus", "0.75", "--memory", "48m", ALPINE, "true")
    assert docker("run", "--name", "partial", "--cpus", "0.75", ALPINE, "echo", "ok") == "ok"
    assert inspect("partial", 750, 24, 8) == "exited"
    docker("rm", "partial")
    print("No cross-rule combination, partial request inherited from the matching rule")
    apply(RULE)
    docker("create", "--name", "held", ALPINE, "id")
    apply(dict(RULE, limits=dict(RULE["limits"], memory_mib=32)))
    docker("start", "held", denied=True)
    assert inspect("held", 500, 48, 16) == "created"
    apply(dict(RULE, limits=dict(cpu_millis=1000, memory_mib=64, pids=32)))
    docker("start", "held")
    assert docker("wait", "held") == "0"
    assert inspect("held", 500, 48, 16) == "exited"
    docker("rm", "held")
    print("A tightened policy blocked start, a wider policy preserved the original limits")
    apply(dict(RULE, repository="*", digest=PIN))
    refused(ALPINE, "id")
    command = ["python3", "-B", "-c", "import statistics;print(statistics.median([12,19,7,25,9]))"]
    assert docker("run", "--name", "median", PYTHON, *command) == "12"
    docker("rm", "median")
    apply(dict(RULE, repository="*"))
    assert docker("run", "--name", "free", ALPINE, "printf", "hello") == "hello"
    docker("rm", "free")
    assert docker("run", "--name", "total", PYTHON, "python3", "-c", "print(sum(range(101)))") == "5050"
    docker("rm", "total")
    print("Pinned Python median and wildcard jobs on both images passed")
    docker("create", "--name", "revoked", ALPINE, "true")
    policy("revoke")
    docker("start", "revoked", denied=True)
    docker("rm", "revoked")
    policy("apply", DEMO)
    refused(ALPINE, "id", "-u")
    refused("--memory", "32m", ALPINE, "id")
    assert "uid=65532 gid=65532" in docker("run", "--name", "exact", ALPINE, "id")
    docker("rm", "exact")
    assert not docker("ps", "-aq")
    print("Revocation and exact v1 compatibility passed")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without Python optimization")
    preflight()
    try:
        trial()
    finally:
        policy("revoke")
        assert policy("show")["state"] == "locked"
