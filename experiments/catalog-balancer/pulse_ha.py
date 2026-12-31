"""Private two-replica Pulse trial. No generic proxying or control operations."""

import asyncio
import json
import os
import re
import ssl
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from membership import LIMIT, Membership, decode, require, validate

LOCAL = "127.0.0.1"
APP, RELAY, FRONT = 18080, 18443, 18081
PERIOD, FRESH, DEADLINE = 5, 13, 2.5
FEED = Path("/run/pulse-feed/snapshot.json")
REQUESTS = ("/health", "/pulse")
REASONS = {200: "OK", 400: "Bad Request", 404: "Not Found", 503: "Service Unavailable"}


def payload(raw, node):
    obj = json.loads(raw)
    if (
        not isinstance(obj, dict)
        or obj.get("node") != node
        or set(obj) != {"node", "uptime", "count", "color"}
        or not re.fullmatch(r"[a-f0-9]{6}", str(obj.get("color")))
        or not isinstance(obj["color"], str)
        or any(
            type(obj[k]) is not int or not 0 <= obj[k] < 2**63
            for k in ("count", "uptime")
        )
    ):
        raise ValueError("Unexpected replica response")
    return obj


def tls(creds, client):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT if client else ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_cert_chain(creds / "identity.crt", creds / "identity.key")
    ctx.load_verify_locations(cafile=str(creds / "peers.crt"))
    return ctx


async def fetch(node, path, remote=None):
    if path not in REQUESTS and not (remote and path == "/catalog"):
        raise ValueError("Invalid path")
    if remote:
        host, name, ctx = remote
        options = {
            "ssl": ctx,
            "server_hostname": name,
            "ssl_handshake_timeout": 1.6,
            "ssl_shutdown_timeout": 0.2,
        }
    else:
        host, options = LOCAL, {}
    async with asyncio.timeout(DEADLINE if remote else 1.4):
        reader, w = await asyncio.open_connection(
            host, RELAY if remote else APP, limit=2048, **options
        )
        try:
            w.write(
                f"GET {path} HTTP/1.0\r\nHost: pulse\r\nConnection: close\r\n\r\n".encode()
            )
            await w.drain()
            header = await reader.readuntil(b"\r\n\r\n")
            if header.split(b"\r\n", 1)[0] not in (
                b"HTTP/1.0 200 OK",
                b"HTTP/1.1 200 OK",
            ):
                raise ValueError("Bad status")
            lengths = re.findall(rb"(?im)^Content-Length: ([0-9]+)\r$", header)
            limit = LIMIT if path == "/catalog" else 512
            if len(lengths) != 1 or not 0 < int(lengths[0]) <= limit:
                raise ValueError("Bad length")
            raw = await reader.readexactly(int(lengths[0]))
            return decode(raw) if path == "/catalog" else payload(raw, node)
        finally:
            w.close()


class Pool:
    def __init__(self, hosts, image):
        self.sources = tuple(sorted(hosts))
        self.catalog = Membership(hosts, image)
        self.bindings = {}
        self.last_catalog_error = set()
        self.hosts = hosts
        self.next = 0
        self.retries = self.unavailable = 0
        self.state = {
            n: {
                "up": False,
                "streak": 0,
                "checked": 0,
                "changed": 0,
                "checks": 0,
                "failed_checks": 0,
                "requests": 0,
                "errors": 0,
                "down_events": 0,
                "last_ms": None,
            }
            for n in self.sources
        }
        self.last = {n: 0 for n in self.sources}
        self.locks = {n: asyncio.Lock() for n in self.sources}

    def available(self, n):
        return (
            n not in self.last_catalog_error
            and self.state[n]["up"]
            and time.monotonic() - self.last[n] < FRESH
            and self.current(n)
        )

    def current(self, n):
        _, binding = self.catalog.inspect(n)
        return binding is not None and binding == self.bindings.get(n)

    def observation(self, n):
        reason, binding = self.catalog.inspect(n)
        if n in self.last_catalog_error and reason != "expired":
            reason, binding = "unavailable", None
        return {
            "membership": reason,
            "instance": binding[0] if binding else None,
            "revision": binding[2] if binding else None,
            "eligible": self.available(n),
        }

    def inventory(self):
        return {
            "service": "pulse",
            "interface": "http",
            "revision": self.catalog.receiver.revision,
            "sources": {n: self.observation(n) for n in self.sources},
            "eligible": [n for n in self.sources if self.available(n)],
        }

    def transition(self, n, up):
        state = self.state[n]
        if not up:
            state["streak"] = 0
        if state["up"] != up:
            state["up"] = up
            state["changed"] = int(time.time())
            state["down_events"] += int(not up)
            print(
                json.dumps({"node": n, "healthy": up, "utc_epoch": state["changed"]}),
                flush=True,
            )

    async def check(self, n):
        state = self.state[n]
        try:
            report = await fetch(n, "/catalog", self.hosts[n])
            if not self.current(n):
                self.transition(n, False)
            self.catalog.update(n, report)
            self.last_catalog_error.discard(n)
        except (
            OSError,
            ValueError,
            RecursionError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
        ):
            self.last_catalog_error.add(n)
            self.transition(n, False)
            return
        _, binding = self.catalog.inspect(n)
        if not binding or self.bindings.get(n) != binding:
            self.transition(n, False)
        self.bindings[n] = binding
        if not binding:
            return
        async with self.locks[n]:
            started = time.monotonic()
            if started - self.last[n] >= FRESH:
                self.transition(n, False)
            state["checks"] += 1
            try:
                await fetch(n, "/health", self.hosts[n])
            except (
                OSError,
                ValueError,
                asyncio.IncompleteReadError,
                asyncio.LimitOverrunError,
            ):
                state["failed_checks"] += 1
                self.transition(n, False)
            else:
                if not self.current(n):
                    self.transition(n, False)
                    return
                self.last[n] = time.monotonic()
                state["streak"] = min(2, state["streak"] + 1)
                if state["streak"] >= 2:
                    self.transition(n, True)
            state["checked"] = int(time.time())
            state["last_ms"] = round((time.monotonic() - started) * 1000, 2)

    async def watch(self, n):
        while True:
            await self.check(n)
            await asyncio.sleep(PERIOD)

    async def request(self, path):
        order = self.sources[self.next :] + self.sources[: self.next]
        candidates = [n for n in order if self.available(n)]
        if candidates and path == "/pulse":
            self.next = (1 + self.sources.index(candidates[0])) % len(self.sources)
        for index, n in enumerate(candidates):
            if not self.available(n):
                continue
            try:
                async with asyncio.timeout(0.7):
                    await self.locks[n].acquire()
            except TimeoutError:
                continue
            try:
                if not self.available(n):
                    continue
                self.retries += int(index > 0)
                obj = await fetch(n, path, self.hosts[n])
                self.state[n]["requests"] += 1
                return 200, obj
            except (
                OSError,
                ValueError,
                asyncio.IncompleteReadError,
                asyncio.LimitOverrunError,
            ):
                self.state[n]["errors"] += 1
                self.transition(n, False)
            finally:
                self.locks[n].release()
        self.unavailable += 1
        return 503, {"error": "no healthy replica"}

    def status(self):
        return {
            "nodes": {
                n: dict(self.state[n], healthy=self.available(n), **self.observation(n))
                for n in self.sources
            },
            "retries": self.retries,
            "unavailable": self.unavailable,
        }

    def metrics(self):
        result = []
        for n in self.sources:
            member = int(self.observation(n)["membership"] == "ready")
            result.append(f'pulse_catalog_member{{node="{n}"}} {member}')
            for key in (
                "healthy",
                "requests",
                "errors",
                "checks",
                "failed_checks",
                "down_events",
                "last_ms",
            ):
                value = self.available(n) if key == "healthy" else self.state[n][key]
                if value is not None:
                    result.append(
                        f'pulse_ha_{key}{{node="{n}"}} {int(value) if isinstance(value, bool) else value}'
                    )
        return "\n".join(
            result
            + [
                f"pulse_ha_retries {self.retries}",
                f"pulse_ha_unavailable {self.unavailable}",
                "",
            ]
        )


def read_snapshot(role, image):
    # A single bounded, atomically replaced file in a private tmpfs mount.
    with FEED.open("rb") as f:
        return validate(decode(f.read(LIMIT + 1)), role, image)


class Service:
    def __init__(self, role, source, image, pool=None):
        self.image = image
        self.role, self.source, self.pool = role, source, pool
        self.active = 0

    async def respond(self, path):
        if path == "/catalog":
            if self.pool:
                return 200, self.pool.inventory()
            try:
                return 200, read_snapshot(self.role, self.image)
            except (OSError, ValueError, RecursionError):
                return 503, {"error": "no validated observation"}
        if path in REQUESTS:
            if self.pool:
                return await self.pool.request(path)
            try:
                return 200, await fetch(self.role, path)
            except (
                OSError,
                ValueError,
                asyncio.IncompleteReadError,
                asyncio.LimitOverrunError,
            ):
                return 503, {"error": "local replica unavailable"}
        if self.pool and path == "/status":
            return 200, self.pool.status()
        if self.pool and path == "/metrics":
            return 200, self.pool.metrics()
        return 404, {"error": "unknown path"}

    async def handle(self, r, w):
        self.active += 1
        try:
            if self.active > 32 or w.get_extra_info("peername")[0] != self.source:
                return
            async with asyncio.timeout(1.0):
                data = await r.readuntil(b"\r\n\r\n")
            match = re.fullmatch(
                rb"GET (/[a-z]+) HTTP/1\.[01]", data.split(b"\r\n", 1)[0]
            )
            code, obj = (
                await self.respond(match[1].decode())
                if match
                else (400, {"error": "invalid request"})
            )
            plain = isinstance(obj, str)
            body = (
                obj if plain else json.dumps(obj, separators=(",", ":")) + "\n"
            ).encode()
            content = "text/plain; version=0.0.4" if plain else "application/json"
            w.write(
                (
                    f"HTTP/1.0 {code} {REASONS[code]}\r\nContent-Type: {content}\r\n"
                    f"Content-Length: {len(body)}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n"
                ).encode()
                + body
            )
            async with asyncio.timeout(1):
                await w.drain()
        except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            w.close()
            self.active -= 1


async def main(role, config, creds):
    client = role == "edge"
    image = (creds / "image").read_text().strip()
    sources = {k: v for k, v in config.items() if k != "edge"}
    require(1 <= len(sources) <= 16 and all(re.fullmatch("[A-Z]", k) for k in sources))
    require(len({v["name"].lower() for v in sources.values()}) == len(sources))
    require(len({v["ip"] for v in sources.values()}) == len(sources))
    ctx = tls(creds, client)
    async with asyncio.TaskGroup() as group:
        if client:
            pool = Pool(
                {n: (v["ip"], v["name"], ctx) for n, v in sources.items()}, image
            )
            for n in sources:
                group.create_task(pool.watch(n))
            svc = Service(role, LOCAL, image, pool)
            server = await asyncio.start_server(
                svc.handle, LOCAL, FRONT, limit=4096, backlog=32
            )
        else:
            svc = Service(role, config["edge"], image)
            server = await asyncio.start_server(
                svc.handle,
                config[role]["ip"],
                RELAY,
                limit=2048,
                ssl=ctx,
                ssl_handshake_timeout=2,
                ssl_shutdown_timeout=0.3,
                backlog=32,
            )
        async with server:
            await server.serve_forever()


if __name__ == "__main__":
    credentials = Path(os.environ["CREDENTIALS_DIRECTORY"])
    asyncio.run(
        main(
            sys.argv[1],
            json.loads((credentials / "hosts.json").read_text()),
            credentials,
        )
    )
