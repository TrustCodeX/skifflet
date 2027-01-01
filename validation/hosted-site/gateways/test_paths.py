import asyncio
import unittest

from paths import Client, unique


class Paths(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.owners = {"A": "alpha", "B": "beta"}
        self.body = {"node": "A", "instance": "alpha", "body": "a-static"}
        self.replies = {9901: self.body, 9902: self.body}
        self.nodes = {
            k: {"instance": v, "revision": "r", "streak": 2, "eligible": True}
            for k, v in self.owners.items()
        }
        self.calls = []

        async def request(port, route):
            if route == "/status":
                return {"nodes": self.nodes}
            self.calls.append(port)
            reply = self.replies[port]
            if reply is None:
                raise ConnectionError()
            if reply == "slow":
                await asyncio.sleep(4)
            return reply

        self.c = Client({"A": 9901, "B": 9902}, self.owners, "r", request)
        await self.c.probe()
        self.assertEqual(await self.c.read(), (503, []))
        await self.c.probe()

    async def test_wrong_owner_retries_once_and_requires_fresh_probes(self):
        self.replies[9901] = {**self.body, "instance": "retired"}
        self.assertEqual((await self.c.read())[0], 200)
        self.assertEqual(self.calls, [9901, 9902])
        self.assertEqual(self.c.eligible(), ["B"])
        self.replies[9901] = self.body
        await self.c.probe()
        self.assertEqual(self.c.eligible(), ["B"])
        await self.c.probe()
        self.assertEqual(self.c.eligible(), ["A", "B"])

    async def test_total_outage(self):
        self.replies = {9901: None, 9902: None}
        self.assertEqual((await self.c.read())[0], 503)
        self.assertEqual(await self.c.read(), (503, []))
        self.assertEqual(self.calls, [9901, 9902])

    async def test_deadline(self):
        self.replies[9901] = "slow"
        code, tries = await self.c.read()
        self.assertEqual((code, tries[0][1], tries[-1][0]), (200, "TimeoutError", "B"))

    async def test_content_and_revision(self):
        self.replies = {k: {**self.body, "body": "other"} for k in self.replies}
        self.assertEqual((await self.c.read())[0], 503)
        self.nodes["B"]["revision"] = "different"
        await self.c.probe()
        await self.c.probe()
        self.assertFalse(self.c.eligible())

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            unique([("key", 1), ("key", 2)])
