"""Translate one private, fixed-read stream to the Gateway lab contract."""

import hashlib
import json
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler

IMAGE = "fixture/site@sha256:65f78922c04336e460bdcba47ce21b7141b5664d66b5a85e81821cc2dfef466a"


def require(ok, why):
    if not ok:
        raise ValueError(why)


class Peer:
    def __init__(self, node, run, exchange):
        require(node in ("A", "B") and re.fullmatch("[0-9a-f]{32}", run), "assignment")
        self.node, self.run, self.exchange = node, run, exchange
        self.lock = threading.Lock()
        self.sequence = 0
        self.first = None
        self.current = None

    def read(self, path):
        require(path in ("/catalog", "/site", "/health"), "route")
        with self.lock:
            nonce = secrets.token_hex(16)
            start = time.monotonic()
            line = self.exchange(nonce)
            require(
                time.monotonic() - start < 1.5 and len(line) <= 1024,
                "late or oversized",
            )
            data = json.loads(line)
            require(
                data.pop("nonce") == nonce
                and data["node"] == self.node
                and data["run"] == self.run,
                "wrong peer or replay",
            )
            require(data["body"] == "a-static", "wrong content")
            for key, n in (
                ("engine", 64),
                ("binding", 64),
                ("revision", 64),
                ("instance", 32),
                ("invocation", 32),
                ("generation", 32),
            ):
                require(re.fullmatch(f"[0-9a-f]{{{n}}}", data[key]), "identity")
            require(re.fullmatch("[0-9a-f-]{36}", data["boot"]), "boot")
            require(
                data["binding"]
                == hashlib.sha256(
                    (data["invocation"] + "-tcp-18080").encode()
                ).hexdigest(),
                "binding",
            )
            if self.first is None:
                self.first = data
            if self.current is not None and self.current != data:
                require(self.current == self.first, "second replacement")
                for k in ("engine", "revision", "generation"):
                    require(data[k] == self.first[k], "deployment drift")
                for k in ("boot", "instance", "invocation"):
                    require(data[k] != self.first[k], "stale owner")
            self.current = data
            self.sequence += 1
            if path == "/catalog":
                return {
                    "schema": "skifflet.catalog.host/v1",
                    "scope": ["skifflet", "pilot", "synthetic"],
                    "host": self.node,
                    "kind": "snapshot",
                    "coverage": "complete",
                    "generation": 1,
                    "sequence": self.sequence,
                    "observed": time.time_ns(),
                    "service": "web",
                    "interface": "http",
                    "address": "127.0.0.1:18080",
                    "image": IMAGE,
                    "ready": True,
                    **{
                        k: data[k]
                        for k in ("revision", "instance", "invocation", "binding")
                    },
                }
            return {k: data[k] for k in ("node", "instance", "body")}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        try:
            payload = json.dumps(self.server.peer.read(self.path)).encode()
        except (OSError, ValueError, KeyError, TypeError):
            self.send_error(503)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)
