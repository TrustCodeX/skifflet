"""Real TLS and HTTP on ephemeral loopback ports with disposable identities."""
import hashlib
import http.client
import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


IMAGE = "fixture/http@sha256:" + "d" * 64


def certificate(name, usage):
    subprocess.run([
        os.environ.get("OPENSSL", "openssl"), "req", "-x509", "-nodes",
        "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-days", "1",
        "-subj", f"/CN={name}.example.invalid",
        "-addext", f"subjectAltName=DNS:{name}.example.invalid",
        "-addext", "basicConstraints=critical,CA:FALSE",
        "-addext", f"extendedKeyUsage={usage}",
        "-keyout", f"{name}.key", "-out", f"{name}.crt",
    ], check=True, stderr=subprocess.DEVNULL)


def snapshot(node, seq):
    run = node.lower() * 31 + "1"
    now = time.time_ns()
    return dict(
        schema="skifflet.catalog.host/v1", scope=["skifflet", "pilot", "synthetic"],
        host=node, kind="snapshot", coverage="complete", generation=1,
        sequence=seq, observed=now, service="pulse", interface="http",
        revision="f" * 64, address="127.0.0.1:18080", image=IMAGE,
        instance=node.lower() * 32, invocation=run, ready=True,
        binding=hashlib.sha256(f"{run}-tcp-18080".encode()).hexdigest(),
    )


class Relay(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        assert self.connection.getpeercert() and self.connection.version() == "TLSv1.3"
        node = self.server.node
        self.server.seen.append(self.path)
        if self.path == "/catalog":
            obj = snapshot(node, len(self.server.seen))
        else:
            assert self.path in ("/health", "/pulse")
            if self.path in self.server.fail:
                node = "wrong"
            obj = dict(node=node, uptime=1, count=2, color="abcdef")
        raw = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def relay(node):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_cert_chain(f"{node}.crt", f"{node}.key")
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations("identity.crt")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    server.node, server.seen, server.fail = node, [], set()
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def call(path, method="GET", code=200):
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        client.request(method, path)
        response = client.getresponse()
        assert response.status == code, (path, response.status)
        raw = response.read()
        return raw.decode() if path == "/metrics" else json.loads(raw)
    finally:
        client.close()


def wait_for(wanted):
    deadline = time.monotonic() + 18
    while time.monotonic() < deadline:
        assert proc.poll() is None
        try:
            if call("/catalog")["eligible"] == wanted:
                return
        except ConnectionRefusedError:
            pass
        time.sleep(.1)
    raise RuntimeError(call("/status"))


def start():
    Path("gateway.json").write_text(json.dumps(config))
    return subprocess.Popen([binary], env=dict(os.environ, CREDENTIALS_DIRECTORY=os.getcwd()))


def stop():
    proc.terminate()
    proc.wait(timeout=5)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("assertions required")
    binary = str(Path(sys.argv[1]).resolve(strict=True))
    with tempfile.TemporaryDirectory() as folder:
        os.chdir(folder)
        certificate("identity", "clientAuth")
        for name in "AB":
            certificate(name, "serverAuth")
        Path("peers.crt").write_bytes(Path("A.crt").read_bytes() + Path("B.crt").read_bytes())
        a, b = servers = [relay(node) for node in "AB"]
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        peers = [dict(host=s.node, name=f"{s.node}.example.invalid",
                      address=f"127.0.0.1:{s.server_port}") for s in servers]
        config = dict(listen=f"127.0.0.1:{port}", route="/demo", peers=peers,
                      service="pulse", interface="http", image=IMAGE)
        peers[0]["name"] = "unexpected.example.invalid"
        proc = start()
        try:
            wait_for(["B"])
            assert not a.seen and call("/demo")["node"] == "B"
        finally:
            stop()
        peers[0]["name"] = "A.example.invalid"
        proc = start()
        try:
            wait_for([])
            call("/demo", code=503)
            call("/demo", "POST", 400)
            call("/pulse", code=404)
            wait_for(["A", "B"])
            assert [call("/demo")["node"] for _ in range(6)] == list("ABABAB")
            a.fail.add("/pulse")
            assert call("/demo")["node"] == "B"
            assert call("/status")["retries"] == 1
            assert call("/catalog")["eligible"] == ["B"]
            b.fail.add("/pulse")
            call("/demo", code=503)
            assert call("/catalog")["eligible"] == []
            assert "pulse_ha_unavailable 2\n" in call("/metrics")
            a.fail.clear()
            b.fail.clear()
            wait_for(["A", "B"])
            a.fail.add("/health")
            wait_for(["B"])
            assert call("/demo")["node"] == "B"
            print("PASS TLS identity, admission, routes, alternation, retry, outage, recovery, failed probe")
        finally:
            stop()
            for server in servers:
                server.shutdown()
                server.server_close()
