"""Offline checks on the exact amd64 archive, without extracting it to disk."""

import gzip
import hashlib
import io
import re
import subprocess
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LIB = "usr/lib/skifflet/"
DOC = "usr/share/doc/skifflet/"
BINARIES = {"skifflet", "job", "counter", "limits"}
SOURCES = {
    "catalog.py": 6,
    "reports.py": 7,
    "impact.py": 7,
    "replay.py": 7,
    "scenarios.py": 7,
    "reader.py": 10,
    "receiver.py": 10,
}
VERSION = "0.1.0~alpha.1"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def archive(package, part):
    blob = subprocess.check_output(["ar", "p", package, part + ".tar.xz"])
    files = {}
    with tarfile.open(fileobj=io.BytesIO(blob)) as entries:
        for entry in entries:
            path = entry.name.removeprefix("./")
            check(
                entry.uid == entry.gid == 0 and not entry.mode & 0o7000,
                "archive ownership or mode",
            )
            check(
                not path.startswith("/") and ".." not in path.split("/"),
                "unexpected path",
            )
            if entry.issym():
                check(
                    part == "data"
                    and path == "usr/bin/skifflet"
                    and entry.linkname == "../lib/skifflet/skifflet",
                    "CLI link",
                )
                files[path] = entry.linkname.encode()
                continue
            check(not entry.mode & 0o022, "writable file")
            if entry.isdir():
                continue
            check(entry.isfile() and path not in files, "invalid member")
            data = entries.extractfile(entry).read()
            scan = gzip.decompress(data) if path.endswith(".gz") else data
            check(
                not re.search(
                    rb"(?<!crates)/(?:Users|home)/[^/\s]+/|-----BEGIN [A-Z ]*PRIVATE KEY-----",
                    scan,
                ),
                f"private material in {path}",
            )
            files[path] = data
    return files


def verify(package):
    control = archive(package, "control")
    data = archive(package, "data")
    check(
        set(control) == {"control", "postinst", "postrm", "prerm", "md5sums"},
        "control scripts",
    )
    for script in ("postinst", "postrm", "prerm"):
        check(
            control[script]
            == (HERE / ("prerm" if script == "prerm" else "reload")).read_bytes(),
            script,
        )
    for line in ("Package: skifflet", "Version: " + VERSION, "Architecture: amd64"):
        check(line in control["control"].decode().splitlines(), "package identity")
    for name in BINARIES:
        elf = data[LIB + name]
        check(elf[:6] == b"\x7fELF\x02\x01" and elf[18:20] == b"\x3e\x00", name)
    expected = {
        name: (ROOT / f"experiments/stage{stage}" / name).read_bytes()
        for name, stage in SOURCES.items()
    }
    expected["preflight"] = (HERE / "preflight").read_bytes()
    check(all(data[LIB + k] == v for k, v in expected.items()), "runtime source drift")
    manifest = {
        line.split()[1]: line.split()[0]
        for line in data[LIB + "manifest"].decode().splitlines()
    }
    check(set(manifest) == set(expected) | BINARIES, "runtime inventory")
    for name, digest in manifest.items():
        check(hashlib.sha256(data[LIB + name]).hexdigest() == digest, name)
    service = "usr/lib/systemd/system/skifflet.service"
    check(data[service] == (HERE / "skifflet.service").read_bytes(), "service drift")
    docs = {
        DOC + x
        for x in (
            "copyright",
            "README.md",
            "third-party.txt.gz",
            "rust-library.html.gz",
        )
    }
    check(data[DOC + "copyright"] == (ROOT / "LICENSE").read_bytes(), "license")
    check(
        data[DOC + "README.md"] == (HERE / "README.md").read_bytes(),
        "documentation drift",
    )
    check(
        set(data)
        == docs
        | {service, "usr/bin/skifflet", LIB + "manifest"}
        | {LIB + x for x in manifest},
        "unreviewed payload",
    )
    print(hashlib.sha256(package.read_bytes()).hexdigest(), package.name)


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
