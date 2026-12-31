"""Offline catalog integration with the same receiver and HTTP routing policy."""

import json
import time
import unittest
from unittest.mock import patch

import membership as m
import pulse_ha as edge
import publisher
from publisher import digest, project

IMAGE = "fixture/http@sha256:" + "d" * 64


def native(host="A", health="healthy", instance=None):
    token = instance or host.lower()
    item = {
        "service": "web",
        "phase": "running",
        "generation": "a" * 32,
        "project": "demo",
        "project_id": "a" * 64,
        "service_id": digest('["' + "a" * 64 + '","web"]'),
        "slot": 1,
        "interface_ready": None,
        "live_instance": token * 32,
        "invocation": token * 31 + "1",
        "service_revision": "e" * 64,
        "image_digest": IMAGE.split("@")[1],
        "health": health,
        "env": {"unused": "sentinel"},
        "bindings": [
            {
                "kind": "loopback",
                "id": digest(token * 31 + "1-tcp-18080"),
                "address": "127.0.0.1",
                "port": 18080,
                "target": 8080,
                "protocol": "tcp",
            }
        ],
    }
    config = {"project": "demo", "host": host, "image": IMAGE}
    ms = time.time_ns() // 1_000_000
    raw = {
        "outcome": "ok",
        "version": [0, 2],
        "schema": "skifflet.catalog.compose/v1",
        "coverage": "authorized-projects",
        "observed_ms": ms,
        "expires_ms": ms + 15000,
        "items": [item],
    }
    return raw, config


def snapshot(host="A", seq=1, health="healthy", instance=None):
    raw, config = native(host, health, instance)
    return project(raw, config, 1, seq, time.time_ns())


class Native(unittest.TestCase):
    def test_original_age_and_service_selection(self):
        raw, config = native()
        raw["items"].insert(0, {"project": "demo", "service": "worker"})
        start = raw["observed_ms"] * 1_000_000
        result = project(raw, config, 1, 1, start + m.TTL - 1)
        self.assertEqual(result["observed"], start)
        for now in (start - 1, start + m.TTL):
            with self.assertRaises(ValueError):
                project(raw, config, 1, 1, now)

    def test_invalid_scope_and_evidence(self):
        raw, config = native()
        item = raw["items"][0]
        for change in (
            {"schema": "other"}, {"coverage": "partial"}, {"expires_ms": 0},
            {"items": []}, {"items": [item, item]},
            {"items": [item | {"project": "another"}]},
            {"items": [item | {"service_id": "f" * 64}]},
            {"items": [item | {"image_digest": "wrong"}]},
            {"items": [item | {"slot": True}]},
            {"items": [item | {"live_instance": None}]},
            {"items": [item | {"invocation": "c" * 32}]},
            {"items": [item | {"bindings": []}]},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                project(raw | change, config, 1, 1, time.time_ns())

    def test_only_native_query(self):
        _, config = native()
        with patch.object(publisher.subprocess, "check_output", return_value=b"{}") as run:
            with self.assertRaises(KeyError):
                publisher.publish(config, 1, 1)
        self.assertEqual(run.call_args.args[0], [
            publisher.CLI, "catalog", "--project", "demo", "--json"
        ])


class Reports(unittest.TestCase):
    def setUp(self):
        self.members = m.Membership(("A", "B"), IMAGE)

    def test_redaction_and_strict_scope(self):
        report = snapshot()
        self.assertNotIn("sentinel", json.dumps(report))
        for override in (
            {"scope": ["wrong"]},
            {"image": "wrong"},
            {"extra": 1},
            {"ready": 1},
            {"binding": ""},
            {"address": "192.0.2.10:8080"},
            {"coverage": "partial"},
            {"host": "B"},
            {"observed": 1},
            {"observed": time.time_ns() + 5 * m.TTL},
        ):
            with self.subTest(override=override), self.assertRaises(ValueError):
                self.members.update("A", report | override)
        self.assertEqual(self.members.receiver.revision, 0)

    def test_invalid_transport(self):
        for raw in (b'{"host":"A","host":"B"}', b" " * 2048 + b"{}", b"{"):
            with self.assertRaises(ValueError):
                m.decode(raw)

    def test_replay_and_conflict(self):
        report = snapshot(seq=2)
        self.members.update("A", report)
        deadline = self.members.deadlines["A"]
        self.assertEqual(self.members.update("A", report), "ignored")
        self.assertEqual(self.members.update("A", snapshot()), "ignored")
        self.assertEqual(self.members.deadlines["A"], deadline)
        with self.assertRaises(ValueError):
            self.members.update("A", report | {"ready": False})
        self.assertIsNone(self.members.inspect("A")[1])
        self.members.update("A", snapshot(seq=3))
        self.assertEqual(self.members.inspect("A")[0], "ready")

    def test_rebinding_and_retirement(self):
        self.members.update("A", snapshot())
        with self.assertRaises(ValueError):
            self.members.update("A", snapshot(seq=2) | {"invocation": "d" * 32})
        self.members.update("A", snapshot(seq=3, instance="c"))
        with self.assertRaises(ValueError):
            self.members.update("A", snapshot(seq=4))

    def test_expired_even_if_wall_clock_stalls(self):
        self.members.update("A", snapshot())
        with patch.object(
            time, "monotonic_ns", return_value=self.members.deadlines["A"]
        ):
            self.assertEqual(self.members.inspect("A"), ("expired", None))


class Routing(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.pool = edge.Pool({"A": "A", "B": "B"}, IMAGE)
        self.data = {n: snapshot(n) for n in self.pool.sources}
        self.fail = set()
        self.calls = []

        async def stub(node, path, remote):
            self.calls.append((node, path))
            if (node, path) in self.fail:
                raise TimeoutError
            if path == "/catalog":
                return self.data[node]
            return {"node": node, "count": 0, "uptime": 8, "color": "bacaba"}

        handle = patch.object(edge, "fetch", stub)
        handle.start()
        self.addCleanup(handle.stop)

    async def tick(self):
        for n in self.pool.sources:
            await self.pool.check(n)

    async def live(self):
        await self.tick()
        self.assertFalse(self.pool.available("A"))
        await self.tick()
        self.assertEqual(self.pool.inventory()["eligible"], ["A", "B"])

    async def send(self):
        status, result = await self.pool.request("/pulse")
        return result["node"] if status == 200 else status

    async def test_balanced_without_synchronous_reports(self):
        self.assertEqual(await self.send(), 503)
        await self.live()
        self.calls.clear()
        self.assertEqual([await self.send() for _ in range(6)], list("ABABAB"))
        self.assertEqual({p for _, p in self.calls}, {"/pulse"})

    async def test_health_and_catalog_are_independent(self):
        await self.live()
        self.fail.add(("A", "/health"))
        await self.tick()
        self.assertEqual(await self.send(), "B")
        self.assertEqual(self.pool.observation("A")["membership"], "ready")
        self.fail.clear()
        self.data["A"] = snapshot(seq=2, health="starting")
        await self.tick()
        self.assertEqual(self.pool.observation("A")["membership"], "unknown")
        self.data["A"] = snapshot(seq=3, health="unhealthy")
        await self.tick()
        self.assertEqual(self.pool.observation("A")["membership"], "unready")
        self.assertEqual(await self.send(), "B")

    async def test_same_port_new_instance_requires_two_probes(self):
        await self.live()
        self.data["A"] = snapshot(seq=2, instance="c")
        await self.tick()
        self.assertFalse(self.pool.available("A"))
        await self.tick()
        self.assertTrue(self.pool.available("A"))
        self.assertEqual(self.pool.observation("A")["instance"], "c" * 32)

    async def test_expiry_and_readmission(self):
        await self.live()
        with patch.object(
            time, "monotonic_ns", return_value=self.pool.catalog.deadlines["A"]
        ):
            self.assertFalse(self.pool.available("A"))
            await self.pool.check("A")
        self.data["A"] = snapshot(seq=2)
        await self.tick()
        self.assertEqual(await self.send(), "B")
        await self.tick()
        self.assertEqual(await self.send(), "A")

    async def test_bad_sender_and_missing_feed(self):
        await self.live()
        self.data["A"] = self.data["B"]
        self.fail.add(("B", "/catalog"))
        await self.tick()
        self.assertEqual(await self.send(), 503)

    async def test_retry_once(self):
        await self.live()
        self.fail.add(("A", "/pulse"))
        self.assertEqual(await self.send(), "B")
        self.assertEqual(self.pool.retries, 1)
        self.assertFalse(self.pool.available("A"))

    async def test_total_failure(self):
        await self.live()
        self.fail.update((n, "/pulse") for n in self.pool.sources)
        self.calls.clear()
        self.assertEqual(await self.send(), 503)
        self.assertEqual(self.calls, [("A", "/pulse"), ("B", "/pulse")])
        self.assertEqual(await self.send(), 503)
        self.assertEqual(len(self.calls), 2)

    async def test_malformed_response_and_disallowed_route(self):
        with self.assertRaises(ValueError):
            edge.payload(b'{"node":"B"}', "A")
        relay = edge.Service("A", "127.0.0.1", IMAGE)
        for path in ("/admin", "/status", "/metrics"):
            self.assertEqual((await relay.respond(path))[0], 404)
