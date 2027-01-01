"""Local negative controls. No network or VM privileges required."""

import socket
import ssl
import sys
import threading
import unittest
from unittest.mock import Mock, patch

import observer


class Request(unittest.TestCase):
    def setUp(self):
        self.connection = Mock()
        self.response = self.connection.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = b"a-static"
        self.headers = {
            "X-Site-Challenge": "fresh",
            "X-Site-Placement": "mapped",
            "Cache-Control": "no-store",
        }
        self.response.getheader.side_effect = self.headers.get

    def fetch(self):
        with (
            patch.object(observer.secrets, "token_hex", return_value="fresh"),
            patch.object(
                observer.http.client, "HTTPSConnection", return_value=self.connection
            ),
        ):
            return observer.read("lab.example", {"mapped": "A1"}, object())["result"]

    def test_bound_to_this_request(self):
        self.assertEqual(self.fetch(), "ok")
        for key, value, expected in [
            ("X-Site-Challenge", "stale", "challenge"),
            ("X-Site-Placement", "retired", "owner"),
            ("CF-Cache-Status", "HIT", "cache"),
            ("Cache-Control", "public", "cache"),
        ]:
            with patch.dict(self.headers, {key: value}):
                self.assertEqual(self.fetch(), expected)
        self.response.read.return_value = b"a-static-more"
        self.assertEqual(self.fetch(), "body")

    def test_no_retry_on_transport_errors_or_redirects(self):
        for exc, result in [
            (TimeoutError(), "timeout"),
            (ssl.SSLError(), "tls"),
            (ConnectionError(), "transport"),
            (None, "http"),
        ]:
            self.connection.reset_mock()
            self.response.status = 302
            self.connection.request.side_effect = exc
            self.assertEqual(self.fetch(), result)
            self.connection.request.assert_called_once()
            self.connection.close.assert_called_once()


class Ownership(unittest.TestCase):
    def test_changed_owner_withdraws_without_sending_body(self):
        trial = Mock()

        def require(ok, reason):
            if not ok:
                raise RuntimeError(reason)

        trial.require = require
        with patch.dict(
            sys.modules, {"trial": trial, "guest": Mock(), "site_reader": Mock()}
        ):
            import placement
        identity = {"instance": "current", "body": "a-static"}
        with (
            socket.socket(socket.AF_UNIX) as listener,
            socket.socket(socket.AF_UNIX) as client,
        ):
            import tempfile

            with tempfile.TemporaryDirectory(dir="/tmp") as folder:
                path = folder + "/test.sock"
                listener.bind(path)
                listener.listen()
                client.settimeout(2)
                client.connect(path)
                stop = threading.Event()
                with patch.object(
                    placement,
                    "observe",
                    return_value={**identity, "instance": "replacement"},
                ):
                    placement.serve(listener, identity, stop)
                self.assertTrue(stop.is_set())
                self.assertEqual(client.recv(32), b"")
