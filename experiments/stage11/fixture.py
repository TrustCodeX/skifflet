"""Fixed one-request mTLS services. No caller-supplied address, port or command."""

import json
import os
import secrets
import socket
import ssl
import sys
import time
from pathlib import Path

HOSTS = {h: f"10.77.11.{i}" for i, h in enumerate("ABCDE", 11)}
CALLERS = ("A", "D", "E")
PROVIDERS = ("B", "C")
PORT = 18443
SCOPE = ["example.test", "lab", "stage11"]
SCHEMA = "skifflet.catalog.host/v1"
DRAIN = Path("/run/skifflet-s11-drain")


def check(ok, why):
    if not ok:
        raise ValueError(why)


def context(server):
    path = Path(os.environ["CREDENTIALS_DIRECTORY"])
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_verify_locations(cafile=str(path / "ca"))
    ctx.load_cert_chain(path / "leaf", path / "key")
    return ctx


def read(sock):
    with sock.makefile("rb") as f:
        body = f.readline(4097)
    check(len(body) <= 4096 and body.endswith(b"\n"), "frame")
    return json.loads(body)


def send(sock, obj):
    body = json.dumps(obj, separators=(",", ":")).encode() + b"\n"
    check(len(body) <= 4096, "size")
    sock.sendall(body)


def call(host, method):
    token = secrets.token_hex(12)
    ctx = context(False)
    with (
        socket.create_connection((HOSTS[host], PORT), timeout=3) as conn,
        ctx.wrap_socket(conn, server_hostname=f"{host}.stage11.test") as sock,
    ):
        send(sock, {"nonce": token, "method": method})
        answer = read(sock)
        check(
            answer["nonce"] == token and answer["host"] == host,
            "peer or request mismatch",
        )
        return answer


def checkout(host, mode):
    paths = {}
    for target in PROVIDERS:
        gateway = mode == "gateway" and host == "A" and target == "C"
        answer = call("B" if gateway else target, "relay" if gateway else "charge")
        paths[target] = answer
    return {
        "paths": paths,
        "placed": any(x["status"] == "charged" for x in paths.values()),
    }


def serve(host):
    instance = secrets.token_hex(16)
    invocation = os.environ["INVOCATION_ID"]
    generation = time.monotonic_ns()
    sequence = 0
    provider = host in PROVIDERS
    service, interface = (
        ("payments", "charge") if provider else ("checkout", "place_order")
    )

    def dispatch(peer, method):
        nonlocal sequence
        draining = host == "B" and DRAIN.exists()
        if method == "report" and peer == "collector":
            sequence += 1
            return {
                "status": "reported",
                "report": {
                    "schema": SCHEMA,
                    "host": host,
                    "scope": SCOPE,
                    "kind": "snapshot",
                    "coverage": "complete",
                    "generation": generation,
                    "sequence": sequence,
                    "observed_ns": time.monotonic_ns(),
                    "service": service,
                    "workload": f"{service}-{host}",
                    "revision": "v1",
                    "instance": instance,
                    "invocation": invocation,
                    "liveness": "live",
                    "drain": "draining" if draining else "accepting",
                    "interface": interface,
                    "ready": True,
                    "source": "fixture",
                    "binding": instance + "-tls",
                    "protocol": "tls-json",
                    "network": "internal",
                    "address": HOSTS[host],
                    "port": PORT,
                },
            }
        if (
            provider
            and method == "charge"
            and (peer in CALLERS or (host == "C" and peer == "B"))
        ):
            if host == "C" and peer == "D":
                return {"status": "denied"}
            return {"status": "drained" if draining else "charged"}
        if method == "relay" and host == "B" and peer == "A":
            if draining:
                return {"status": "drained"}
            other = call("C", "charge")
            return {"status": other["status"], "upstream": other}
        if (
            not provider
            and peer in ("driver", "collector")
            and method in ("direct", "gateway")
        ):
            return {"status": "checked", **checkout(host, method)}
        if host == "E" and peer == "collector" and method == "prior":
            return {"status": "checked", "paths": {"C": call("C", "charge")}}
        if host == "E" and peer == "collector" and method == "only-b":
            return {"status": "checked", "paths": {"B": call("B", "charge")}}
        return {"status": "forbidden"}

    ctx = context(True)
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((HOSTS[host], PORT))
        listener.listen(8)
        while True:
            conn, _ = listener.accept()
            with conn:
                conn.settimeout(4)
                try:
                    with ctx.wrap_socket(conn, server_side=True) as sock:
                        ((kind, dns),) = sock.getpeercert()["subjectAltName"]
                        check(
                            kind == "DNS" and dns.endswith(".stage11.test"),
                            "certificate",
                        )
                        req = read(sock)
                        res = dispatch(dns.removesuffix(".stage11.test"), req["method"])
                        send(
                            sock,
                            {
                                "host": host,
                                "instance": instance,
                                "nonce": req["nonce"],
                                **res,
                            },
                        )
                except (OSError, ValueError, KeyError, TypeError):
                    print("request rejected", file=sys.stderr, flush=True)


def collect(mode):
    evidence = []

    def observe(caller, method):
        result = call(caller, method)
        check(result["status"] == "checked", "caller")
        evidence.append({"at": time.monotonic(), "result": result})

    if mode == "stale":
        observe("E", "prior")
        time.sleep(21)
    reports = []
    for host in HOSTS:
        msg = call(host, "report")
        check(
            msg["status"] == "reported"
            and msg["report"]["host"] == host
            and msg["instance"] == msg["report"]["instance"],
            "authenticated identity",
        )
        reports.append(
            {"principal": host, "received": time.monotonic(), "frame": msg["report"]}
        )
    for h in CALLERS if mode != "inventory" else ():
        observe(
            h,
            "only-b"
            if h == "E" and mode == "stale"
            else "gateway"
            if mode == "gateway"
            else "direct",
        )
    return {
        "mode": mode,
        "reports": reports,
        "evidence": evidence,
        "now": time.monotonic(),
    }


def measure(mode):
    # The driver can request new orders. It has no access to reports or predictions.
    check(call("C", "report")["status"] == "forbidden", "driver read a report")
    rounds = []
    for _ in range(3):
        rounds.append({h: call(h, mode) for h in CALLERS})
    return {"mode": mode, "rounds": rounds, "at": time.monotonic()}


def main():
    check(os.getuid() != 0, "unprivileged process required")
    status = dict(
        x.split(":", 1) for x in Path("/proc/self/status").read_text().splitlines()
    )
    check(
        int(status["CapBnd"], 16) == 0 and int(status["NoNewPrivs"]) == 1, "privileges"
    )
    check(
        {
            x.split(":", 1)[0].strip()
            for x in Path("/proc/net/dev").read_text().splitlines()[2:]
        }
        == {"lo", "enp0s8"},
        "network namespace",
    )
    check(
        not any(
            x.split()[1] == "00000000"
            for x in Path("/proc/net/route").read_text().splitlines()[1:]
        ),
        "default route",
    )
    role, arg = sys.argv[1:]
    if role == "serve" and arg in HOSTS:
        serve(arg)
    elif role == "collect" and arg in ("direct", "stale", "gateway", "inventory"):
        print(json.dumps(collect(arg)))
    elif role == "measure" and arg in ("direct", "gateway"):
        print(json.dumps(measure(arg)))
    else:
        raise ValueError("unsupported fixture")


if __name__ == "__main__":
    main()
