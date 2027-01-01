"""Loopback-only, two-image OCI fixture for the delegated lab profile."""

import hashlib
import hmac
import http.server
import json
import os
import re
import ssl
from pathlib import Path


def load(root):
    data = {}

    def add(kind, ref):
        if not re.fullmatch("sha256:[0-9a-f]{64}", ref):
            raise ValueError("invalid digest")
        body = (root / "blobs" / ref[7:]).read_bytes()
        if len(body) > 1024 * 1024 or hashlib.sha256(body).hexdigest() != ref[7:]:
            raise ValueError("invalid fixture")
        data[f"/v2/acme/site/{kind}/{ref}"] = body
        return json.loads(body) if kind == "manifests" else None

    refs = (root / "refs").read_text().splitlines()
    if len(set(refs)) != 2 or len(refs) != 2:
        raise ValueError("two distinct references required")
    for name in refs:
        repo, _, ref = name.partition("@")
        if repo != "registry.example/acme/site":
            raise ValueError("unexpected repository")
        manifest = add("manifests", ref)
        for blob in [manifest["config"], *manifest["layers"]]:
            add("blobs", blob["digest"])
    return data


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        values = self.headers.get_all("Authorization") or []
        if len(values) != 1 or not hmac.compare_digest(
            values[0].encode("latin1"), self.server.bearer
        ):
            self.send_error(401)
            return
        data = self.server.images.get(self.path)
        if data is None:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.oci.image.manifest.v1+json"
                         if "/manifests/" in self.path else "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Server(http.server.HTTPServer):
    def get_request(self):
        sock, address = super().get_request()
        sock.settimeout(5)
        try:
            return self.tls.wrap_socket(sock, server_side=True), address
        except Exception:
            sock.close()
            raise


def serve(port):
    credentials = Path(os.environ["CREDENTIALS_DIRECTORY"])
    token = (credentials / "token").read_bytes().removesuffix(b"\n")
    if not re.fullmatch(rb"[a-f0-9]{64}", token):
        raise ValueError("invalid fixture token")
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(credentials / "certificate", credentials / "key")
    with Server(("127.0.0.1", port), Handler) as server:
        server.images = load(Path(__file__).resolve().parent)
        server.bearer = b"Bearer " + token
        server.tls = tls
        server.serve_forever()


if __name__ == "__main__":
    serve(443)
