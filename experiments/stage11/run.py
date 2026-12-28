"""Management coordinator. Run once per fresh private evidence directory."""

import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from forecast import CASES, HOSTS, check

PRIVATE = HERE / "target"
UNIT = "/opt/skifflet-stage11/unit.sh"
DRAIN = "/run/skifflet-s11-drain"


def remote(host, cmd):
    guest = uuid.UUID((PRIVATE / f"{host}.check").read_text().split()[0])
    guard = f'set -e; test "$(sudo -n cat /sys/class/dmi/id/product_uuid)" = {guest}; '
    return subprocess.check_output(
        ["ssh", "-F", str(PRIVATE / "config"), f"stage11-{host}", guard + cmd],
        timeout=55,
        text=True,
    )


def save(path, data):
    with path.open("x") as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())


def capture(folder, name, role, mode):
    body = remote("A", f"sudo -n {UNIT} {role} {mode}")
    save(folder / name, body)
    check(json.loads(body)["mode"] == mode, "unexpected mode")


def drive(folder, mode):
    # No forecast data is passed to any guest. Always exercise all three clients.
    capture(folder, "before", "measure", mode)
    remote("B", f"test ! -e {DRAIN}")
    try:
        remote("B", f"sudo -n mkdir -m 0755 {DRAIN}")
        capture(folder, "during", "measure", mode)
    finally:
        remote(
            "B",
            f"if test -d {DRAIN}; then sudo -n rmdir {DRAIN}; fi; test ! -e {DRAIN}",
        )
    capture(folder, "restored", "measure", mode)
    capture(folder, "recheck", "collect", mode)


def run(root, case):
    folder = root / case
    folder.mkdir()
    mode = "gateway" if case == "gateway" else "direct"
    capture(folder, "sample", "collect", "stale" if case == "stale" else mode)
    inputs = [folder / "sample"]
    if case == "replacement":
        remote(
            "C",
            f"sudo -n systemctl stop skifflet-s11-fixture; sudo -n {UNIT} serve C; sleep 1; systemctl is-active --quiet skifflet-s11-fixture",
        )
        capture(folder, "inventory", "collect", "inventory")
        inputs.append(folder / "inventory")
    frozen = subprocess.check_output(
        [sys.executable, "-IB", HERE / "forecast.py", *inputs], text=True, timeout=10
    )
    save(folder / "forecast", frozen)
    save(folder / "sha256", hashlib.sha256(frozen.encode()).hexdigest())
    drive(folder, mode)
    print(case, "restored", flush=True)


def main():
    os.umask(0o077)
    run_id = time.strftime("run-%Y%m%d-%H%M%S", time.gmtime())
    root = PRIVATE / run_id
    root.mkdir()
    print(run_id, flush=True)
    identities = set()
    for h in HOSTS:
        info = remote(
            h,
            f"test ! -e {DRAIN}; systemctl is-active --quiet skifflet-s11-fixture; sudo -n cat /sys/class/dmi/id/product_uuid",
        )
        identities.add(info.strip())
    check(len(identities) == 5, "five distinct guests required")
    for case in CASES:
        run(root, case)


if __name__ == "__main__":
    main()
