"""Operator safety timer for this dedicated guest deployment only."""

import re
import sqlite3
import subprocess
from pathlib import Path

ROOT = Path("/opt/skifflet-v0300")
MARKER = Path("/run/skifflet-v0300/execution-enabled")


def main():
    MARKER.unlink(missing_ok=True)
    subprocess.run(["systemctl", "stop", "skifflet-v0300-standalone.service"], check=False)
    db = sqlite3.connect("file:/var/lib/skifflet-v0300/ledger.db?mode=ro", uri=True)
    for (key,) in db.execute("SELECT invocation FROM standalone WHERE retired=0"):
        if not key or not re.fullmatch("[0-9a-f]{32}", key):
            continue
        unit = f"skifflet-{key}.service"
        command = subprocess.check_output(
            ["systemctl", "show", unit, "-p", "ExecStart", "--value"], text=True
        )
        if f"path={ROOT}/skifflet-engine " in command:
            subprocess.run(["systemctl", "stop", unit], check=True)


if __name__ == "__main__":
    main()
