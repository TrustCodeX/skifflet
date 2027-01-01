"""Offline tests for the preparation policy."""

import gzip
import io
import json
import tarfile
import tempfile
import unittest
import urllib.error
from pathlib import Path, PurePosixPath
from unittest.mock import patch

import prepare as p


class Preparation(unittest.TestCase):
    def test_bearer_header_rejects_malformed_input(self):
        self.assertEqual(p.bearer_header(io.BytesIO(b"example.A-_+/==\n")), "Bearer example.A-_+/==")
        for value in (b"", b"\n", b"x\ny", b"x\r\n", b"test value", b"=",
                      b"x=a", b"x\x00", b"\xff", b"a" * 4097, b"a" * 4096 + b"\n\n"):
            with self.subTest(size=len(value)), self.assertRaisesRegex(ValueError, "^invalid registry credential$"):
                p.bearer_header(io.BytesIO(value))

    def test_bearer_refusal_does_not_redirect_or_downgrade(self):
        repo = "registry.example/acme/site"
        image = repo + "@sha256:" + "a" * 64
        env = {"SKIFFLET_CLOUD_WORKER": "1", "SKIFFLET_REGISTRY_AUTH": "bearer"}
        for status in (301, 302, 307, 308, 401, 403, 500):
            with self.subTest(status=status), patch.dict(p.os.environ, env), \
                    patch.object(Path, "read_bytes", return_value=json.dumps({"repositories": [repo]}).encode()), \
                    patch.object(p.os, "fdopen", return_value=io.BytesIO(b"lab-only")), \
                    patch("ssl.create_default_context"), patch("http.client.HTTPSConnection") as client:
                conn = client.return_value
                conn.getresponse.return_value.status = status
                with self.assertRaisesRegex(ValueError, "^registry refused$"):
                    p.source(image, None, public={})
                self.assertEqual(client.call_count, 1)
                self.assertEqual(client.call_args.args[0], "registry.example")
                conn.request.assert_called_once_with(
                    "GET", "/v2/acme/site/manifests/sha256:" + "a" * 64,
                    headers={"Authorization": "Bearer lab-only"})
                conn.close.assert_called_once()

    def test_bearer_is_not_read_for_unlisted_repository(self):
        env = {"SKIFFLET_CLOUD_WORKER": "1", "SKIFFLET_REGISTRY_AUTH": "bearer"}
        with patch.dict(p.os.environ, env), patch.object(p.os, "fdopen") as read, \
                patch.object(Path, "read_bytes", return_value=b'{"repositories":["registry.example/acme/site"]}'), \
                patch("http.client.HTTPSConnection") as client:
            with self.assertRaisesRegex(ValueError, "invalid delegated"):
                p.source("other.example/acme/site@sha256:" + "a" * 64, None, public={})
            read.assert_not_called()
            client.assert_not_called()

    def test_delegated_worker_requires_exact_digest_and_refuses_redirect(self):
        repo = "registry.example/acme/site"
        pinned = repo + "@sha256:" + "a" * 64
        with patch.dict(p.os.environ, {"SKIFFLET_CLOUD_WORKER": "1"}), \
             patch.object(Path, "read_bytes", return_value=json.dumps({"repositories": [repo]}).encode()), \
             patch("ssl.create_default_context"), patch("http.client.HTTPSConnection") as client:
            for denied in [repo + ":latest", pinned.replace("/site", "/sites"), pinned.upper()]:
                with self.assertRaisesRegex(ValueError, "invalid delegated"):
                    p.source(denied, None, public={})
            client.assert_not_called()
            conn = client.return_value
            response = conn.getresponse.return_value
            response.status = 307
            with self.assertRaisesRegex(ValueError, "registry refused"):
                p.source(pinned, None, public={})
            conn.request.assert_called_once_with("GET", "/v2/acme/site/manifests/sha256:" + "a" * 64)
            conn.close.assert_called_once()
            response.status = 200
            response.read.return_value = json.dumps({"schemaVersion": 2, "mediaType": p.MANIFEST}).encode()
            with self.assertRaises(ValueError):
                p.source(pinned, None, public={})

    def test_automatic_pull_rejects_tag_drift_before_layer_requests(self):
        raw = json.dumps({
            "schemaVersion": 2,
            "mediaType": p.INDEX,
            "manifests": [{
                "mediaType": p.MANIFEST,
                "size": 1000,
                "digest": "sha256:" + "1" * 64,
                "platform": {"os": "linux", "architecture": "amd64"},
            }],
        }).encode()
        with patch.dict(p.os.environ, {"SKIFFLET_EXPECTED_MANIFEST": "sha256:" + "2" * 64}):
            with patch.object(p, "get", side_effect=[b'{"token":"synthetic"}', raw]) as fetch:
                with self.assertRaisesRegex(ValueError, "reviewed binding"):
                    p.source("library/alpine:3.22", None, public={})
                self.assertEqual(fetch.call_count, 2)

    def test_read_only_aliases_stay_in_the_final_layer(self):
        def archive(target):
            data = io.BytesIO()
            with tarfile.open(fileobj=data, mode="w") as tar:
                info = tarfile.TarInfo("file")
                tar.addfile(info)
                link = tarfile.TarInfo("alias")
                link.type = tarfile.LNKTYPE
                link.linkname = target
                tar.addfile(link)
            return data.getvalue()

        entries = {}
        p.apply_layer(entries, archive("file"), 10, final_aliases=True)
        self.assertEqual(entries[PurePosixPath("alias")][1], "file")
        for target in ("../file", "/file", "missing"):
            with self.assertRaises(ValueError):
                p.apply_layer({}, archive(target), 10, final_aliases=True)
        with self.assertRaises(ValueError):
            p.apply_layer({}, archive("file"), 10)

        p.apply_layer(
            entries, archive("file"), 10, final_aliases=True, application=True
        )
        self.assertTrue(entries[PurePosixPath("alias")][0].issym())
        for bad in ("../file", "missing", "/file"):
            with self.assertRaises(ValueError):
                p.apply_layer(
                    {}, archive(bad), 10, final_aliases=True, application=True
                )

    def test_application_links_are_charged_as_copies(self):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w") as tar:
            folder = tarfile.TarInfo("data")
            folder.type = tarfile.DIRTYPE
            folder.mode = 0o2755
            tar.addfile(folder)
            file = tarfile.TarInfo("data/café")
            file.size = 3
            tar.addfile(file, io.BytesIO(b"abc"))
            link = tarfile.TarInfo("copy")
            link.type = tarfile.LNKTYPE
            link.linkname = file.name
            tar.addfile(link)
        entries = {}
        p.apply_layer(entries, data.getvalue(), 4, application=True)
        self.assertEqual(entries[PurePosixPath("data")][0].mode, 0o755)
        self.assertEqual(entries[PurePosixPath("copy")][1], b"abc")
        with (
            patch.object(p, "APP_EXPANDED", 5),
            tempfile.TemporaryDirectory() as d,
            self.assertRaisesRegex(ValueError, "materialized root budget"),
        ):
            p.unpack([data.getvalue()], Path(d), application=True)

    def test_pax_fields_do_not_authorize_escaping_paths(self):
        for metadata in ({"path": "../outside"}, {"SCHILY.xattr.user.foo": "x"}):
            data = io.BytesIO()
            with tarfile.open(fileobj=data, mode="w") as tar:
                file = tarfile.TarInfo("safe")
                file.pax_headers = metadata
                tar.addfile(file)
            with self.assertRaises(ValueError):
                p.apply_layer({}, data.getvalue(), 4, application=True)

    def test_server_projection_requires_exact_diff_and_complete_files(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w"):
            pass
        raw = buf.getvalue()

        def read(*_):
            return gzip.compress(raw)

        fs = {"type": "layers", "diff_ids": ["sha256:" + "0" * 64]}
        with self.assertRaisesRegex(ValueError, "server diff ID"):
            p.server_files("redis", [{"size": 1}], fs, read)
        fs["diff_ids"] = ["sha256:" + p.digest(raw)]
        with self.assertRaisesRegex(ValueError, "incomplete runtime"):
            p.server_files("redis", [{"size": 1}], fs, read)

    def test_corrupt_blobs_and_wrong_length(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sha = p.digest(b"good")
            descriptor = {
                "size": 4,
                "mediaType": p.OCI + "config.v1+json",
                "digest": "sha256:" + sha,
            }
            read = p.source("alpine", root)
            for payload in (b"evil", b"good!", b"goo"):
                (root / sha).write_bytes(payload)
                with self.assertRaisesRegex(ValueError, "descriptor mismatch"):
                    read(descriptor, "config.v1+json")

    def test_platform_mismatch_before_layer(self):
        replies = iter(
            [
                {
                    "schemaVersion": 2,
                    "mediaType": p.OCI + "manifest.v1+json",
                    "config": {},
                },
                {"os": "linux", "architecture": "arm64"},
            ]
        )
        with self.assertRaisesRegex(ValueError, "platform"):
            p.image("alpine", p.PINS["alpine"], lambda *_: json.dumps(next(replies)))

    def test_redirect_discards_authorization(self):
        with patch.object(p.urllib.request, "build_opener") as factory:
            client = factory.return_value
            response = client.open.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b"blob"
            redirect = urllib.error.HTTPError(
                "https://registry-1.docker.io/",
                307,
                "move",
                {"Location": "https://production.cloudfront.docker.com/example"},
                None,
            )
            client.open.side_effect = [redirect, client.open.return_value]
            self.assertEqual(
                p.get(
                    "https://registry-1.docker.io/", {"Authorization": "dummy"}, 4, True
                ),
                b"blob",
            )
            self.assertFalse(client.open.call_args.args[0].has_header("Authorization"))
            redirect.headers["Location"] = "https://example.invalid/blob"
            client.open.side_effect = [redirect]
            with self.assertRaisesRegex(ValueError, "unexpected blob host"):
                p.get("https://registry-1.docker.io/", {}, 4, True)

    def test_no_path_or_link_escape(self):
        self.assertEqual(
            p.link_target(PurePosixPath("usr/bin/cat"), "/bin/busybox"),
            "../../bin/busybox",
        )
        with self.assertRaises(ValueError):
            p.link_target(PurePosixPath("lib/loader"), "../../host")

    def test_unsafe_members_rejected_before_writes(self):
        for members in (
            [("../outside", tarfile.REGTYPE)],
            [("/absolute", tarfile.REGTYPE)],
            [("x", tarfile.LNKTYPE)],
            [("x", tarfile.CHRTYPE)],
            [(".wh...", tarfile.REGTYPE)],
            [("x", tarfile.REGTYPE), ("x", tarfile.REGTYPE)],
            [("x", tarfile.SYMTYPE), ("x/child", tarfile.REGTYPE)],
        ):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w") as archive:
                for name, kind in members:
                    entry = tarfile.TarInfo(name)
                    entry.type = kind
                    archive.addfile(entry)
            with tempfile.TemporaryDirectory() as tmp, self.subTest(members=members):
                with self.assertRaises(ValueError):
                    p.unpack([buf.getvalue()], Path(tmp))
                self.assertFalse(list(Path(tmp).iterdir()))


def layer(*items):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in items:
            entry = tarfile.TarInfo(name)
            if data is None:
                entry.type = tarfile.DIRTYPE
                entry.mode = 0o755
            elif isinstance(data, str):
                entry.type = tarfile.SYMTYPE
                entry.linkname = data
            else:
                entry.size = len(data)
            tar.addfile(entry, io.BytesIO(data) if isinstance(data, bytes) else None)
    return buf.getvalue()


class Layers(unittest.TestCase):
    def test_whiteouts_apply_only_to_lower_entries(self):
        lower = layer(
            ("d", None),
            ("d/stale", b"old"),
            ("gone", None),
            ("gone/child", b"x"),
            ("replaced", b"old"),
        )
        upper = layer(
            ("d/new", b"new"),
            ("d/.wh..wh..opq", b""),
            (".wh.gone", b""),
            ("replaced", b"fresh"),
            (".wh.replaced", b""),
        )
        state = {}
        p.apply_layer(state, lower, 32)
        p.apply_layer(state, upper, 32)
        self.assertEqual({str(k) for k in state}, {"d", "d/new", "replaced"})
        self.assertEqual(state[PurePosixPath("replaced")][1], b"fresh")

    def test_replace_directory_and_file(self):
        state = {}
        p.apply_layer(state, layer(("dir", None), ("dir/old", b"x"), ("file", b"x")), 8)
        p.apply_layer(
            state, layer(("dir", b"y"), ("file", None), ("file/new", b"z")), 8
        )
        self.assertEqual({str(k) for k in state}, {"dir", "file", "file/new"})

    def test_refuse_writes_through_inherited_links_and_bad_masks(self):
        state = {}
        p.apply_layer(state, layer(("alias", "real")), 8)
        for entry in [
            ("alias/f", b"no"),
            ("alias/.wh.f", b""),
            (".wh.bad", b"x"),
            (".wh..", b""),
            (".wh...", b""),
            (".wh.x", None),
        ]:
            with self.assertRaises(ValueError):
                p.apply_layer(state.copy(), layer(entry), 8)
        with self.assertRaises(ValueError):
            p.apply_layer({}, layer(("a", b"1"), ("b", b"2")), 1)

    def test_public_namespace_and_direct_manifest(self):
        raw = json.dumps(
            {"schemaVersion": 2, "mediaType": p.DOCKER["manifest.v1+json"]}
        ).encode()
        pin = {}
        with patch.object(p, "get", side_effect=[b'{"token":"demo"}', raw]) as get:
            p.source("sample/demo:edge", None, public=pin)
            self.assertTrue(
                get.call_args_list[0].args[0].endswith("repository:sample/demo:pull")
            )
            self.assertEqual(
                get.call_args.args[0],
                "https://registry-1.docker.io/v2/sample/demo/manifests/edge",
            )
            self.assertEqual(pin["manifest"], p.digest(raw))
            with self.assertRaises(ValueError):
                p.select(raw, "sha256:" + "0" * 64)

    def test_public_index_is_unambiguous(self):
        desc = {
            "mediaType": p.MANIFEST,
            "platform": {"os": "linux", "architecture": "amd64"},
            "digest": "sha256:" + "a" * 64,
            "size": 612,
        }

        def index(*items):
            return json.dumps(
                {"schemaVersion": 2, "mediaType": p.INDEX, "manifests": items}
            ).encode()

        self.assertEqual(p.select(index(desc))["size"], 612)
        for raw in (
            index(),
            index(desc, desc),
            index({**desc, "size": 999999}),
            index({**desc, "mediaType": "other"}),
        ):
            with self.assertRaises(ValueError):
                p.select(raw)
        with self.assertRaises(ValueError):
            p.select(index(desc), "sha256:" + p.digest(index(desc)))

    def test_public_rejects_paths_before_traffic(self):
        with patch.object(p, "get") as get:
            for name in (
                "other.example/a:tag",
                "org/name:tag?x",
                "org/../x:1",
                "team/tool@sha256:bad",
            ):
                with self.assertRaises(ValueError):
                    p.source(name, None, public={})
            get.assert_not_called()

    def test_hub_tag_drift_fails_before_publication(self):
        pin = {
            "manifest": "a" * 64,
            "size": 612,
            "hub": {"repository": "example", "tag": "latest"},
        }
        desc = {
            "platform": {"os": "linux", "architecture": "amd64"},
            "digest": "sha256:" + "b" * 64,
            "size": 612,
            "mediaType": p.OCI + "manifest.v1+json",
        }
        index = {
            "schemaVersion": 2,
            "mediaType": p.OCI + "index.v1+json",
            "manifests": [desc],
        }
        with (
            patch.object(
                p,
                "get",
                side_effect=[b'{"token":"example"}', json.dumps(index).encode()],
            ) as get,
            patch.object(Path, "open") as publish,
        ):
            with self.assertRaisesRegex(ValueError, "tag changed"):
                p.source("oci@sha256:" + pin["manifest"], None, True, pin)
            self.assertEqual(
                get.call_args.args[0],
                "https://registry-1.docker.io/v2/library/example/manifests/latest",
            )
            publish.assert_not_called()

    def test_index_must_select_a_unique_reviewed_child(self):
        pin = p.PINS["bash"]
        target = {
            "platform": {"os": "linux", "architecture": "amd64"},
            "size": pin["size"],
            "mediaType": p.OCI + "manifest.v1+json",
            "digest": "sha256:" + pin["manifest"],
        }
        other = dict(target, platform={"os": "linux", "architecture": "arm64"})

        def check(*descs):
            p.check_index(
                json.dumps(
                    {
                        "schemaVersion": 2,
                        "mediaType": p.OCI + "index.v1+json",
                        "manifests": descs,
                    }
                ),
                pin,
            )

        check(other, target)
        for invalid in [
            [other],
            [target, target],
            [dict(target, digest="sha256:" + "0" * 64)],
            [dict(target, size=1)],
        ]:
            with self.assertRaises(ValueError):
                check(*invalid)

    def test_ordered_diff_ids_and_total_limit(self):
        archives = [layer(("a", b"a")), layer(("b", b"b"))]
        config = {
            "os": "linux",
            "architecture": "amd64",
            "config": {
                "Cmd": ["/bin/sh"],
                "WorkingDir": "/",
                "Env": [
                    "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
                ],
            },
            "rootfs": {
                "type": "layers",
                "diff_ids": ["sha256:" + p.digest(d) for d in archives],
            },
        }
        manifest = {
            "schemaVersion": 2,
            "mediaType": p.OCI + "manifest.v1+json",
            "config": {},
            "layers": [{"size": 100}] * 2,
        }

        def read(layers):
            replies = iter(
                [
                    json.dumps(manifest),
                    json.dumps(config),
                    *(gzip.compress(d) for d in layers),
                ]
            )
            return p.image("alpine", p.PINS["alpine"], lambda *_: next(replies))

        self.assertEqual(read(archives), archives)
        with self.assertRaisesRegex(ValueError, "diff ID"):
            read(reversed(archives))
        with (
            patch.object(p, "MAX_BYTES", len(archives[0]) + 1),
            self.assertRaisesRegex(ValueError, "expanded budget"),
        ):
            read(archives)


if __name__ == "__main__":
    unittest.main()
