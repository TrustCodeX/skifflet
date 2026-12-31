"""Operator safety timer for this dedicated guest deployment only."""

import re
import sqlite3
import subprocess
from pathlib import Path

ROOT = Path("/opt/skifflet-v0370")
MARKER = Path("/etc/skifflet-v0370/execution.json")


def main():
    MARKER.unlink(missing_ok=True)
    db = sqlite3.connect("file:/var/lib/skifflet-v0370/ledger.db?mode=ro", uri=True)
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
