"""Exercise root, volume, output and tmpfs lifetimes in a private guest."""

import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
import policy

OUTPUT = Path("/srv/skifflet-v0160/output")
LOG = OUTPUT / "log"
SCRIPT = (
    "test ! -f /scratch/x; echo new >/scratch/x; "
    "if test -f /state/x; then echo retry >>/export/log; "
    "else echo first >>/export/log; echo root >/state/x; echo kept >>/records/log; sleep 2; exit 3; fi; "
    "exec /bin/busybox sleep 180"
)


def model(name, command, writer):
    ref = Path("refs").read_text().splitlines()[1]
    text = f"""name: {name}
services:
  app:
    image: "{ref}"
    pull_policy: never
    entrypoint: ["/bin/sh"]
    command: ["-ec", "{command}"]
    restart: "on-failure:1"
    read_only: {str(not writer).lower()}
    healthcheck:
      disable: true
    volumes:
      - records:/records{"" if writer else ":ro,nocopy"}
"""
    if writer:
        text += """      - type: bind
        target: /export
        source: /srv/skifflet-v0160/output
        read_only: false
        bind: {create_host_path: false}
      - type: tmpfs
        target: /scratch
        tmpfs: {size: 1048576}
"""
    return text + "volumes:\n  records: {}\n"


def generate():
    config = json.load(sys.stdin)
    config["projects"] = {}
    identity = list(map(int, Path("../output.pin").read_text().split()))
    for name in ("alpha", "beta", "reader"):
        writer = name != "reader"
        cmd = (
            SCRIPT
            if writer
            else "if echo no >/records/forbidden; then exit 8; fi; exec /bin/busybox sleep 180"
        )
        file = name + ".yaml"
        Path(file).write_text(model(name, cmd, writer))
        grant = {"users": {"app": 65528}}
        if writer:
            grant["output"] = identity
        config["projects"][policy.revision(policy.model(file))] = grant
    print(json.dumps(config, indent=2))


def test():
    import parallel_projects as p

    g = p.g
    state = g.STATE

    def digest():
        return {
            f.relative_to(state): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in (state / "images").rglob("*")
            if not f.is_symlink() and f.is_file()
        }

    before = digest()
    assert before and not list(OUTPUT.iterdir())
    pin = OUTPUT.stat()
    assert pin.st_uid == 65528
    other = OUTPUT.with_name("parked")
    assert not other.exists()
    OUTPUT.rename(other)
    try:
        OUTPUT.mkdir(mode=0o700)
        os.chown(OUTPUT, 65528, 65528)
        p.change("alpha", "up", "changed", "rejected")
        assert not p.t.volumes()
    finally:
        OUTPUT.rmdir()
        other.rename(OUTPUT)
    print("Substituted bind refused before provisioning.")
    layers = []
    for n in (1, 2):
        p.change("alpha", "up", f"up{n}")
        p.g.until(
            lambda n=n: (
                LOG.exists() and LOG.read_text().splitlines() == ["first", "retry"] * n
            )
        )
        row = p.rows("alpha")["app"]
        assert row["restarts"] == 1
        layers.append(row["storage"]["layer"])
        root = state / row["invocation"] / "bundle/rootfs"
        assert (root / "state/x").read_text() == "root\n"
        assert root.stat().st_ino == int(
            (state / ("layer-" + layers[-1]) / "identity").read_text().split(":")[1]
        )
        assert not (root / "scratch/x").exists()
        vid = p.t.volumes()["alpha_records"]
        records = state / "volumes" / vid / "log"
        assert (records.parent / "origin").read_bytes() == b"from-image\n"
        assert records.read_text() == "kept\n" * n
        if n == 1:
            first = vid
            p.change("beta", "up", "duplicate", "conflict")
            p.change("reader", "up", "reader")
            reader = p.t.volumes()["reader_records"]
            assert reader != vid and not list((state / "volumes" / reader).iterdir())
            p.change("reader", "down", "read-stop")
        else:
            assert vid == first and layers[0] != layers[1]
        p.change("alpha", "down", f"down{n}")
        assert not (state / ("layer-" + layers[-1])).exists()
        print("Verified generation", n, "with one retry and a fresh tmpfs.")
    assert (
        before == digest()
        and OUTPUT.stat().st_ino == pin.st_ino
        and OUTPUT.stat().st_uid == pin.st_uid
    )
    assert (
        records.read_text() == "kept\nkept\n"
        and LOG.read_text() == "first\nretry\n" * 2
    )
    g.cli("volume", "rm", "alpha_records", "--id", reader, outcome="conflict")
    (records.parent / "origin").unlink()
    records.unlink()
    LOG.unlink()
    for name, ident in (("alpha", vid), ("reader", reader)):
        assert g.cli("volume", "rm", name + "_records", "--id", ident)["removed"]
    assert not p.t.volumes()
    print("Retained bind, scoped volume and unchanged image verified.")


if __name__ == "__main__":
    if sys.argv[1:] == ["generate"]:
        generate()
    else:
        import parallel_projects

        parallel_projects.run(test, ["alpha", "reader", "beta"])
