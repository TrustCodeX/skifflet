"""Isolated observer with temporary mutual TLS identities on loopback."""

import contextlib
import json
import os
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

from exercise import read
from relay import IMAGE, Handler, require


def certificate(root, name, usage):
    host = f"{name}.example.invalid"
    subprocess.run(
        [
            os.environ.get("OPENSSL", "openssl"),
            "req",
            "-x509",
            "-nodes",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:P-256",
            "-days",
            "1",
            "-subj",
            f"/CN={host}",
            "-addext",
            f"subjectAltName=DNS:{host}",
            "-addext",
            "basicConstraints=critical,CA:FALSE",
            "-addext",
            f"extendedKeyUsage={usage}",
            "-keyout",
            f"{name}.key",
            "-out",
            f"{name}.crt",
        ],
        cwd=root,
        check=True,
        stderr=subprocess.DEVNULL,
    )


@contextlib.contextmanager
def listener(binary, peers, revision):
    require(set(peers) == {"A", "B"}, "placements")
    with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
        root = Path(folder)
        certificate(root, "identity", "clientAuth")
        targets = []
        for name in "AB":
            certificate(root, name, "serverAuth")
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_3
            ctx.load_cert_chain(root / f"{name}.crt", root / f"{name}.key")
            ctx.verify_mode = ssl.CERT_REQUIRED
            ctx.load_verify_locations(root / "identity.crt")
            server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
            server.peer = peers[name]
            server.socket = ctx.wrap_socket(server.socket, server_side=True)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            stack.callback(server.shutdown)
            targets.append(
                {
                    "host": name,
                    "address": f"127.0.0.1:{server.server_port}",
                    "name": f"{name}.example.invalid",
                }
            )
        (root / "peers.crt").write_bytes(
            b"".join((root / f"{name}.crt").read_bytes() for name in "AB")
        )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        config = {
            "listen": f"127.0.0.1:{port}",
            "route": "/site",
            "service": "web",
            "interface": "http",
            "image": IMAGE,
            "site_revision": revision,
            "peers": targets,
        }
        (root / "gateway.json").write_text(json.dumps(config))
        proc = subprocess.Popen(
            [str(Path(binary).resolve(strict=True))],
            cwd=folder,
            env={**os.environ, "CREDENTIALS_DIRECTORY": folder},
        )
        try:
            yield port
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def wait_for(port, expected):
    deadline = time.monotonic() + 22
    while time.monotonic() < deadline:
        try:
            code, result = read(port, "/catalog")
            if code == 200 and result["eligible"] == expected:
                return
        except ConnectionRefusedError:
            pass
        time.sleep(0.25)
    raise RuntimeError("admission timed out")
