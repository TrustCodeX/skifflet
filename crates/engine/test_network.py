"""Private resolver packet tests without binding sockets."""

import os
import socket
import unittest
from typing import ClassVar
from unittest.mock import patch

# Packet tests also run on build hosts without Linux network namespaces.
with patch.object(os, "CLONE_NEWNET", getattr(os, "CLONE_NEWNET", None), create=True):
    from network import answer


class Resolver(unittest.TestCase):
    members: ClassVar = {b"api": "10.42.0.2", b"sales": "10.42.0.3"}
    packet = bytes.fromhex("dead01000001000000000000") + b"\5SALES\0\0\1\0\1"

    def test_authoritative_zero_ttl(self):
        response = answer(self.packet, "10.42.0.2", self.members)
        self.assertEqual(response[:12], bytes.fromhex("dead85000001000100000000"))
        self.assertEqual(response[12:-16], self.packet[12:])
        self.assertEqual(
            response[-10:], bytes(4) + b"\0\4" + socket.inet_aton("10.42.0.3")
        )

    def test_nodata_and_withdrawal(self):
        ipv6 = self.packet[:-4] + b"\0\x1c\0\1"
        self.assertEqual(
            answer(ipv6, "10.42.0.2", self.members)[2:8], bytes.fromhex("850000010000")
        )
        self.assertEqual(
            answer(self.packet, "10.42.0.2", {b"api": "10.42.0.2"})[2:8],
            bytes.fromhex("850300010000"),
        )

    def test_non_member_and_malformed(self):
        self.assertIsNone(answer(self.packet, "10.42.0.1", self.members))
        for data in (
            b"",
            self.packet[:-1],
            self.packet + b"x",
            self.packet[:12] + b"\xc0\x0c\0\1\0\1",
        ):
            self.assertIsNone(answer(data, "10.42.0.2", self.members))
