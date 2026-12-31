"""Read only the test job cgroup from the operator side."""
import re
import sqlite3
import time
from pathlib import Path

db = sqlite3.connect("file:/var/lib/skifflet-v0340/ledger.db?mode=ro", uri=True)
for _ in range(120):
    row = db.execute("SELECT invocation FROM standalone WHERE name='sized' AND retired=0").fetchone()
    if row and row[0] and re.fullmatch("[0-9a-f]{32}", row[0]):
        group = Path("/sys/fs/cgroup/skifflet.slice") / f"skifflet-{row[0]}.service/workload"
        try:
            if (group / "cgroup.procs").read_text().strip():
                for key in ("cpu.max", "memory.max", "pids.max"):
                    print((group / key).read_text().strip())
                break
        except FileNotFoundError:
            pass
    time.sleep(0.1)
else:
    raise RuntimeError("No live workload cgroup for the test job")
