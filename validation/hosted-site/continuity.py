"""Compare synthetic client receipts with independent scoped exports. Offline only."""

import csv
import re
import sys
from pathlib import Path

PHASES = ("published", "rollback", "power-loss", "upgrade", "downgrade", "rebuilt", "restored")
SCOPES = ("a-live", "b-live", "a-preview", "b-preview")
HEADER = ["run", "scope", "revision", "receipt", "payload_sha256", "event"]
LIMIT = 10000


def read(path, run):
    rows = {}
    events = set()
    coverage = set()
    with path.open(encoding="ascii", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        if next(reader, None) != HEADER:
            raise ValueError("unexpected header")
        for row in reader:
            if len(row) != len(HEADER) or len(rows) >= LIMIT:
                raise ValueError("invalid row or budget")
            trial, scope, version, receipt, digest, event = row
            if trial != run or scope not in SCOPES or version not in ("v1", "v2"):
                raise ValueError("incorrect trial, scope or revision")
            if not all(re.fullmatch("[0-9a-f]{32}", token) for token in (receipt, event)):
                raise ValueError("invalid identifier")
            if not re.fullmatch("[0-9a-f]{64}", digest):
                raise ValueError("invalid payload digest")
            if receipt in rows or event in events:
                raise ValueError("duplicate receipt or notification")
            events.add(event)
            rows[receipt] = (scope, version, digest, event)
            coverage.add((scope, version))
    if len(coverage) != 2 * len(SCOPES):
        raise ValueError("missing scope or revision")
    return rows


def compare(directory, run):
    if not re.fullmatch("[0-9a-f]{32}", run):
        raise ValueError("invalid run identifier")
    expected = read(directory / "ack.csv", run)
    for phase in PHASES:
        if read(directory / (phase + ".csv"), run) != expected:
            raise ValueError("receipt mismatch at " + phase)
    return len(expected)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: continuity.py DIRECTORY RUN")
    try:
        count = compare(Path(sys.argv[1]), sys.argv[2])
    except (OSError, csv.Error, ValueError):
        sys.exit("BLOCKED: missing, invalid or inconsistent private evidence")
    print(f"{count} receipt records agree across {len(PHASES)} exports. Paid launch remains blocked.")
