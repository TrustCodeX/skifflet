"""Private resolver packet tests without binding sockets."""

import os
import socket
import unittest
from io import StringIO
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import MagicMock, call, patch

# Packet tests also run on build hosts without Linux network namespaces.
with patch.object(os, "CLONE_NEWNET", getattr(os, "CLONE_NEWNET", None), create=True):
    import network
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


class PrivateForwarding(unittest.TestCase):
    """Model both namespace types without touching a real sysctl or namespace."""

    setting = "/proc/sys/net/ipv4/ip_forward"

    def setUp(self):
        def mock(name):
            obj = patch.object(network, name, create=True)
            self.addCleanup(obj.stop)
            return obj.start()

        self.files = mock("open")
        self.os = mock("os")
        self.os.environ = {"SKIFFLET_PILOT_NETNS": "1"}
        self.os.getppid.return_value = 42
        self.inodes = {
            "/proc/self/ns/net": 99,
            "/proc/1/ns/net": 1,
            "/proc/42/ns/net": 2,
        }
        self.os.stat.side_effect = lambda path: SimpleNamespace(
            st_ino=self.inodes[path]
        )
        self.links = mock("socket").if_nameindex
        self.links.return_value = [(1, "lo")]
        self.routes = mock("subprocess").check_output
        self.routes.return_value = b""

    def test_default_refuses_forwarding_without_writing(self):
        for env in ({}, {"SKIFFLET_PILOT_NETNS": "0"}):
            with self.subTest(env=env):
                self.os.environ = env
                self.files.reset_mock()
                self.files.return_value = StringIO("1\n")
                with self.assertRaisesRegex(RuntimeError, "forwarding enabled"):
                    network.private_forwarding_off(99, {"lo"})
                self.files.assert_called_once_with(self.setting, encoding="ascii")

    def test_stale_target_host_parent_and_orphan_are_refused(self):
        for inode, parent, expected in [
            (99, 42, 77),
            (1, 42, 1),
            (2, 42, 2),
            (99, 1, 99),
        ]:
            with self.subTest(inode=inode, parent=parent):
                self.inodes["/proc/self/ns/net"] = inode
                self.os.getppid.return_value = parent
                with self.assertRaisesRegex(RuntimeError, "isolated"):
                    network.private_forwarding_off(expected, {"lo"})
                self.files.assert_not_called()

    def test_unexpected_links_or_default_routes_prevent_access(self):
        with self.assertRaisesRegex(RuntimeError, "interface"):
            network.private_forwarding_off(99, {"lo", "eth0"})
        for routes in ([b"default"], [b"", b"default"]):
            self.routes.side_effect = routes
            with self.assertRaisesRegex(RuntimeError, "route"):
                network.private_forwarding_off(99, {"lo"})
        self.files.assert_not_called()

    def test_resolver_and_endpoint_clear_then_verify(self):
        for links in ({"lo"}, {"lo", "eth0"}, {"lo", "eth0", "eth1"}):
            with self.subTest(links=links):
                self.links.return_value = list(enumerate(links))
                self.files.reset_mock()
                writer = MagicMock()
                self.files.side_effect = [StringIO("1\n"), writer, StringIO("0\n")]
                network.private_forwarding_off(99, links)
                writer.__enter__.return_value.write.assert_called_once_with("0\n")
                read = call(self.setting, encoding="ascii")
                self.assertEqual(
                    self.files.call_args_list,
                    [read, call(self.setting, "w", encoding="ascii"), read],
                )

    def test_already_disabled_is_read_only(self):
        self.files.side_effect = [StringIO("0\n"), StringIO("0\n")]
        network.private_forwarding_off(99, {"lo"})
        self.assertEqual(
            self.files.call_args_list, [call(self.setting, encoding="ascii")] * 2
        )

    def test_failed_write_and_bad_readback_abort(self):
        self.files.side_effect = [StringIO("1\n"), PermissionError()]
        with self.assertRaises(PermissionError):
            network.private_forwarding_off(99, {"lo"})
        self.files.side_effect = [StringIO("1\n"), StringIO(), StringIO("1\n")]
        with self.assertRaisesRegex(RuntimeError, "forwarding enabled"):
            network.private_forwarding_off(99, {"lo"})
