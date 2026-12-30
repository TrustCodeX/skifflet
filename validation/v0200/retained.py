"""Manual restart, stop, resume and final retirement for a private root."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
import parallel_projects as p
import storage


def test():
    g = p.g
    assert not storage.LOG.exists()
    p.change("alpha", "up", "root")

    def wait(n):
        g.until(
            lambda: (
                storage.LOG.exists()
                and storage.LOG.read_text().splitlines() == ["first"] + ["retry"] * n
            )
        )
        return p.rows("alpha")["app"]

    a = wait(1)
    p.t.compose("alpha.yaml", "restart", "app", "--request", "restart")
    b = wait(2)
    p.change("alpha", "stop", "stop")
    assert p.ps("alpha")["phase"] == "stopped"
    assert (
        g.STATE / ("layer-" + a["storage"]["layer"]) / "rootfs/state/x"
    ).read_bytes() == b"root\n"
    g.cli("rmi", p.t.STOCK, outcome="conflict")
    vid = p.t.volumes()["alpha_records"]
    g.cli("volume", "rm", "alpha_records", "--id", vid, outcome="conflict")
    p.change("reader", "up", "independent")
    other = p.t.volumes()["reader_records"]
    p.change("reader", "down", "finished")
    assert g.cli("volume", "rm", "reader_records", "--id", other)["removed"]
    p.change("alpha", "up", "resume")
    c = wait(3)
    assert len({a["invocation"], b["invocation"], c["invocation"]}) == 3
    assert a["container"] == b["container"] == c["container"]
    assert len({a["instance"], b["instance"], c["instance"]}) == 3
    assert all(r["instance"] and r["instance"] == r["live_instance"] for r in (a, b, c))
    assert a["storage"] == b["storage"] == c["storage"]
    p.change("alpha", "down", "retire")
    vid = p.t.volumes()["alpha_records"]
    root = g.STATE / "volumes" / vid
    assert (root / "origin").read_bytes() == b"from-image\n" and (
        root / "log"
    ).read_bytes() == b"kept\n"
    for path in [root / "origin", root / "log", storage.LOG]:
        path.unlink()
    assert g.cli("volume", "rm", "alpha_records", "--id", vid)["removed"]
    print(
        "Automatic retry, selected restart and stop/up kept the same container and root."
    )


if __name__ == "__main__":
    p.run(test, ["alpha", "reader"])
