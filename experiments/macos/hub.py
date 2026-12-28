"""Admit only the reviewed Linux ARM64 hello-world image in the isolated guest."""
import base64
import gzip
import hashlib
import io
import json
import tarfile

MANIFEST = "5099b89d7666cc2186cad769ddc262ddc7c335b33f5fe79f9ffe50a01282b23e"
EXECUTABLE = "aadcf773dad62f26c8fc7f2e4a0298aaca63ec90ec0e2e467191479baa20baec"
OUTPUT = "3824ba559f64bf1d449ab4ba7a0337b1a57b074a199a5253fa8a89b524c585b0"


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def blob(descriptor, media, data):
    check(descriptor == {"digest": "sha256:" + digest(data), "size": len(data),
                         "mediaType": "application/vnd.oci.image." + media}, "wrong OCI descriptor")
    return data


def payload(archive):
    # Read exactly one regular member. No archive path is passed to the filesystem.
    with tarfile.open(mode="r:", fileobj=io.BytesIO(archive)) as tar:
        entries = tar.getmembers()
        check(len(entries) == 1, "extra member")
        entry = entries[0]
        check(entry.name == "hello" and entry.type == tarfile.REGTYPE and
              (entry.uid, entry.gid, entry.mode, entry.size) == (0, 0, 0o755, 5200), "wrong member")
        data = tar.extractfile(entry).read()
        check(digest(data) == EXECUTABLE, "unexpected binary")
        return data


def configuration(config):
    check((config["os"], config["architecture"], config["variant"]) == ("linux", "arm64", "v8"), "platform")
    check(config["config"] == {"Cmd": ["/hello"], "WorkingDir": "/",
                              "Env": ["PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"]},
          "image config")


class Image:
    def __init__(self, data):
        # The concatenated lengths are part of the pinned profile.
        check(len(data) == 1027 + 592 + 3149 and digest(data[:1027]) == MANIFEST, "manifest")
        manifest = json.loads(data[:1027])
        check(manifest["schemaVersion"] == 2 and manifest["mediaType"] ==
              "application/vnd.oci.image.manifest.v1+json", "manifest type")
        config = json.loads(blob(manifest["config"], "config.v1+json", data[1027:1619]))
        configuration(config)
        layer, = manifest["layers"]
        packed = blob(layer, "layer.v1.tar+gzip", data[1619:])
        archive = gzip.GzipFile(fileobj=io.BytesIO(packed)).read(7169)
        check(len(archive) == 7168 and config["rootfs"] ==
              {"type": "layers", "diff_ids": ["sha256:" + digest(archive)]}, "layer diff ID")
        self.program = payload(archive)
        self.output = None

    def prepare(self, path, token, profile, template):
        check(digest(template.read_bytes()) == profile["template"], "template drift")
        root = path / "bundle/rootfs"
        root.mkdir(parents=True)
        for point in ("proc", "tmp", "dev"):
            (root / point).mkdir()
            (root / point).chmod(0o555)
        binary = root / "hello"
        binary.write_bytes(self.program)
        binary.chmod(0o555)
        check(digest(binary.read_bytes()) == profile["fixture"] == EXECUTABLE, "binary drift")
        root.chmod(0o555)
        spec = template.read_text().replace("@ID@", token).replace('["/fixture", "@MODE@"]', '["/hello"]')
        check(json.loads(spec)["process"]["args"] == ["/hello"], "incorrect command")
        config = root.parent / "config.json"
        config.write_text(spec)
        config.chmod(0o444)
        root.parent.chmod(0o555)
        (path / "runtime").mkdir()
        return digest(config.read_bytes())

    def verify_output(self, journal):
        messages = [json.loads(line)["MESSAGE"] for line in journal.splitlines()]
        # journald skips empty lines. Preserve the order and all other whitespace.
        data = "\n".join(m for m in messages if m != "").encode("ascii")
        check(digest(data) == OUTPUT, "unexpected journal output")
        self.output = base64.b64encode(data).decode("ascii")
        return self.output
