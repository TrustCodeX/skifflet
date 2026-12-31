"""Run from the selected login in a dedicated fresh VM. Only native admin uses sudo."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
SALES = HERE / "sales.json"
DEMO = "/etc/skifflet-v0330/demo.json"
APP, REPORT, CLEAN = json.loads(SALES.read_bytes())["rules"]
ALPINE = "alpine:3.22"
DATA = "sales-data"
PORT = "127.0.0.1:18080:8080/tcp"


def call(*args, data=None, denied=False):
    result = subprocess.run(args, text=True, input=data, capture_output=True, timeout=40)
    assert (result.returncode != 0) == denied, (args[:5], result.returncode, result.stderr, result.stdout[:350])
    return result.stdout.strip()


def docker(*args, **kwargs):
    return call("docker", *args, **kwargs)


def native(*args, **kwargs):
    return json.loads(call("sudo", "-n", "skifflet", *args, "--json", **kwargs))


def policy(*args, **kwargs):
    return native("policy", *args, **kwargs)


def locked():
    assert policy("show")["state"] == "locked"


def access():
    assert call("id", "-u") != "0"
    assert call("systemctl", "is-active", "skifflet-v0330-guard.timer") == "active"
    assert Path("/usr/local/bin/docker").resolve() == Path("/opt/skifflet-v0330/docker")
    assert docker("context", "show") == "skifflet"
    assert docker("version", "--format", "{{.Client.Version}} {{.Server.Version}}") == "29.9.3 0.33.0-dev.1"
    for path in ["/run/skifflet-v0330-jobs/native.sock", "/run/skifflet-v0330/api.sock"]:
        with socket.socket(socket.AF_UNIX) as s:
            try:
                s.connect(path)
            except PermissionError:
                continue
            raise AssertionError("unexpected native access")
    for action in ["show", "revoke"]:
        call("skifflet", "policy", action, denied=True)
    assert not docker("ps", "-aq") and not native("volume", "ls")["items"]
    assert APP["argv"][4:] == (HERE / "sales.py").read_text().splitlines()
    print("Direct CLI, private native sockets and unprivileged administration refusals verified")


def policies():
    locked()
    docker("create", ALPINE, "id", denied=True)
    assert policy("validate", SALES)["state"] == "valid"
    locked()
    assert policy("apply", DEMO)["state"] == "applied"
    current = policy("show")
    for document in ["{", '{"version":2,"rules":[]}', SALES.read_text().replace(APP["digest"], "sha256:" + "0"*64)]:
        rejected = policy("apply", "-", data=document, denied=True)
        assert rejected["outcome"] == "rejected"
        assert policy("show") == current
    call("sudo", "-n", "skifflet", "policy", "apply", "-", data=" "*16385, denied=True)
    assert policy("show") == current
    key = docker("create", "--name", "revoked", ALPINE, "id")
    policy("revoke")
    locked()
    docker("start", key, denied=True)
    assert json.loads(docker("inspect", key))[0]["State"]["Status"] == "created"
    docker("rm", key)
    result = policy("apply", "-", data=SALES.read_text())
    assert result["sha256"] == hashlib.sha256(SALES.read_bytes()).hexdigest()
    assert policy("show")["policy"] == json.loads(SALES.read_bytes())
    docker("create", ALPINE, "id", denied=True)
    docker("create", "-v", DATA + ":/data", ALPINE, *REPORT["argv"], denied=True)
    assert not native("volume", "ls")["items"]
    print("Validation, failed update preservation, stdin, revocation and resource denial verified")


def request(method, path, expected):
    for _ in range(60 if method == "GET" else 1):
        conn = http.client.HTTPConnection("127.0.0.1", 18080, timeout=2)
        try:
            conn.request(method, path, headers={"Connection": "close"})
            response = conn.getresponse()
            assert response.status == expected, response.status
            body = response.read(4096)
            return json.loads(body) if expected == 200 else None
        except (OSError, http.client.HTTPException):
            if method != "GET":
                raise
            time.sleep(0.1)
        finally:
            conn.close()
    raise AssertionError("No HTTP response")


def serve():
    return docker("run", "-d", "--init", "--name", "sales", "-v", DATA + ":/data",
                  "-p", PORT, APP["image"].removeprefix("library/"), *APP["argv"])


def retire(key):
    assert docker("stop", key) == key
    assert docker("wait", key) in ("0", "143")
    docker("rm", key)


def workload():
    key = serve()
    assert request("GET", "/orders", 200) == {"count": 0, "cents": 0}
    volume = native("volume", "inspect", DATA)["id"]
    for amount in (1250, 3499, 751):
        request("POST", f"/orders/{amount}", 201)
    request("POST", "/orders/0", 400)
    expected = {"count": 3, "cents": 5500}
    assert request("GET", "/orders", 200) == expected
    print("Three accepted orders, one invalid order refused:", expected)
    policy("revoke")
    locked()
    assert request("GET", "/orders", 200) == expected
    retire(key)
    assert policy("apply", SALES)["state"] == "applied"
    replacement = serve()
    assert replacement != key and request("GET", "/orders", 200) == expected
    assert native("volume", "inspect", DATA)["id"] == volume
    retire(replacement)
    report = docker("run", "--name", "report", "-v", DATA + ":/data:ro", ALPINE, *REPORT["argv"])
    assert report == "orders=3 cents=5500", report
    docker("rm", "report")
    print("Replacement and read-only Alpine report:", report)
    docker("run", "--name", "cleanup", "-v", DATA + ":/data", ALPINE, *CLEAN["argv"])
    docker("rm", "cleanup")
    assert native("volume", "rm", DATA, "--id", volume)["removed"]


def finish():
    assert not native("volume", "ls")["items"] and not docker("ps", "-aq")
    assert policy("apply", DEMO)["state"] == "applied"
    docker("create", ALPINE, "sh", denied=True)
    docker("create", ALPINE, "id", "-u", denied=True)
    assert docker("run", "--name", "demo", ALPINE, "id") == "uid=65532 gid=65532"
    docker("rm", "demo")
    assert not docker("ps", "-aq")
    print("Only the reviewed identity demo is authorized")


if __name__ == "__main__":
    if not __debug__ or os.getuid() == 0:
        sys.exit("Run as the selected terminal user with assertions enabled")
    access()
    policies()
    workload()
    finish()
