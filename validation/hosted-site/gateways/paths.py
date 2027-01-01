"""Fixed, read-only ADR 0090 client for two authenticated loopback tunnels."""

import asyncio
import json
import time


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    data = dict(pairs)
    require(len(pairs) == len(data), "duplicate field")
    return data


async def fetch(port, route):
    require(route in ("/status", "/site"), "unknown route")
    reader, writer = await asyncio.open_connection("127.0.0.1", port, limit=8192)
    try:
        writer.write(f"GET {route} HTTP/1.0\r\nHost: localhost\r\n\r\n".encode())
        await writer.drain()
        headers = (await reader.readuntil(b"\r\n\r\n")).decode("ascii").split("\r\n")
        if headers[0] == "HTTP/1.0 503 Service Unavailable":
            raise ConnectionError("unavailable")
        require(headers[0] == "HTTP/1.0 200 OK", "response status")
        fields = unique([line.lower().split(": ", 1) for line in headers[1:] if line])
        size = int(fields["content-length"])
        require(0 < size <= 4096 and "transfer-encoding" not in fields, "framing")
        return json.loads(await reader.readexactly(size), object_pairs_hook=unique)
    finally:
        writer.close()


class Client:
    def __init__(self, ports, owners, revision, request=fetch):
        require(
            set(ports) == set(owners) == set("AB") and len(set(ports.values())) == 2,
            "pair",
        )
        require(
            all(type(i) is int and 1024 <= i <= 65535 for i in ports.values()), "port"
        )
        require(
            len(set(owners.values())) == 2 and all(owners.values()) and revision,
            "owners",
        )
        self.ports = dict(ports)
        self.owners = dict(owners)
        self.revision = revision
        self.request = request
        self.streak = dict.fromkeys("AB", 0)
        self.until = dict.fromkeys("AB", 0)
        self.next = "A"

    def eligible(self):
        return [
            n for n in "AB" if self.streak[n] == 2 and self.until[n] > time.monotonic()
        ]

    async def check(self, n):
        try:
            data = await asyncio.wait_for(self.request(self.ports[n], "/status"), 1)
            nodes = data["nodes"]
            require(set(nodes) == set(self.owners), "scope")
            for k, v in nodes.items():
                require(
                    v["eligible"] is True
                    and v["streak"] == 2
                    and v["instance"] == self.owners[k]
                    and v["revision"] == self.revision,
                    "deployment",
                )
        except (
            ValueError,
            KeyError,
            TypeError,
            OSError,
            EOFError,
            asyncio.LimitOverrunError,
        ):
            self.streak[n] = 0
            return False
        now = time.monotonic()
        self.streak[n] = 1 if now >= self.until[n] else min(2, self.streak[n] + 1)
        self.until[n] = now + 3
        return True

    async def probe(self):
        return list(await asyncio.gather(*(self.check(n) for n in "AB")))

    async def read(self):
        attempts = []
        start = time.monotonic()
        active = self.eligible()
        for n in (self.next, "B" if self.next == "A" else "A"):
            if n not in active or n not in self.eligible():
                continue
            at = time.monotonic()
            remaining = 2.5 - (at - start)
            if remaining <= 0:
                break
            try:
                obj = await asyncio.wait_for(
                    self.request(self.ports[n], "/site"), min(1.2, remaining)
                )
                guest = obj["node"]
                require(
                    obj
                    == {
                        "node": guest,
                        "body": "a-static",
                        "instance": self.owners[guest],
                    },
                    "response",
                )
            except (
                ValueError,
                KeyError,
                TypeError,
                OSError,
                EOFError,
                asyncio.LimitOverrunError,
            ) as exc:
                self.streak[n] = 0
                attempts.append([n, type(exc).__name__, time.monotonic() - at])
                continue
            attempts.append([n, guest, time.monotonic() - at])
            self.next = "B" if n == "A" else "A"
            return 200, attempts
        return 503, attempts
