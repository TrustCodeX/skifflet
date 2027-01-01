"""Disposable registry checks. Run only through guest.py inside the lab VM."""

import hashlib
import os
import secrets
import subprocess
import time
from pathlib import Path


class PrivateRegistry:
    def __init__(self, ctx):
        self.ctx = ctx
        self.values = [secrets.token_urlsafe(48) for _ in range(3)]
        self.current = 0
        self.redirect = False
        self.requests = []
        self.directory = Path("/run/skifflet-registry")
        self.directory.mkdir(mode=0o700)
        self.path = self.directory / hashlib.sha256(b"registry.example/acme/site").hexdigest()

    def install(self, value):
        tmp = self.directory / "new"
        with tmp.open("xb") as f:
            os.fchmod(f.fileno(), 0o400)
            f.write(value.encode() + b"\n")
        tmp.replace(self.path)

    def authorize(self, request):
        kind = "manifest" if "/manifests/" in request.path else "blob"
        expected = "Bearer " + self.values[self.current]
        if request.path == "/forbidden":
            self.requests.append("followed")
            request.send_error(403)
            return False
        if request.headers.get_all("Authorization") != [expected]:
            self.requests.append("unauthorized")
            request.send_response(401)
            request.send_header("WWW-Authenticate", 'Bearer realm="https://registry.example/forbidden"')
        elif self.redirect:
            self.requests.append("redirect")
            request.send_response(307)
            request.send_header("Location", "https://registry.example/forbidden")
        else:
            self.requests.append((self.current, kind))
            return True
        request.end_headers()
        return False

    def refusal(self, contacted=None):
        start = len(self.requests)
        result = self.ctx.api({"op": "pull", "image": self.ctx.refs[0]})
        images = self.ctx.state / "images"
        if result == 8:
            for _ in range(100):
                if not list(images.glob(".pull-*")):
                    break
                time.sleep(0.1)
        else:
            assert result == 12
        assert not list(images.glob(".pull-*"))
        assert not list(images.glob("oci-*"))
        assert self.requests[start:] == ([] if contacted is None else [contacted])

    def negative(self):
        self.refusal()
        self.install(self.values[0])
        self.path.chmod(0o644)
        self.refusal()
        self.path.chmod(0o400)
        alias = self.directory / "alias"
        self.path.rename(alias)
        self.path.symlink_to(alias)
        self.refusal()
        self.path.unlink()
        self.path.hardlink_to(alias)
        self.refusal()
        self.install("malformed token")
        self.refusal()
        self.install(self.values[2])
        self.refusal("unauthorized")
        self.install(self.values[0])
        self.redirect = True
        self.refusal("redirect")
        self.redirect = False
        assert self.ctx.api({"op": "read-token", "path": str(self.path)}) == 13
        self.requests.clear()
        self.ctx.Registry.manifests = 0
        self.ctx.log("credential refusals passed")

    def verify(self, step, agent):
        expected = [(i, kind) for i in range(min(step + 1, 2))
                    for kind in ("manifest", "blob", "blob")]
        assert self.requests == expected
        if step == 0:
            self.current = 1
            self.install(self.values[1])
            self.ctx.log("credential rotated")
        if step != 2:
            return
        paths = [p for root in (self.ctx.state, Path("/run/test-agent"))
                 for p in root.rglob("*") if not p.is_symlink() and p.is_file()]
        paths.extend(Path(f"/proc/{agent.pid}/{name}") for name in ("cmdline", "environ"))
        for p in paths:
            self.check(p.read_bytes())
        self.check(subprocess.check_output(
            ["journalctl", "-u", "skifflet-v0380", "--no-pager"]))
        self.ctx.log("private reads verified and evidence checked")

    def check(self, data):
        if any(value.encode() in data for value in self.values):
            raise AssertionError("credential appeared in evidence")
