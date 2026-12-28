"""Check the additional save acknowledgement on the private startup records."""

import json
import struct
import sys
from collections import Counter
from pathlib import Path


def audit(root):
    counts = Counter()
    intents = list(root.glob("*/intent"))
    if len(intents) != 1600:
        raise ValueError("expected one isolated 100-round batch")
    for intent in intents:
        d = intent.parent
        case = json.loads(intent.read_text())["case"]
        _, entered, _, _, saved = struct.unpack_from(
            "=IIIII", (d / "gate").read_bytes()
        )
        sent = case not in {"cancel", "claimed", "unclaimed", "retry", "armfail"}
        if entered != int(sent) or saved != entered or (d / "start").exists() != sent:
            raise ValueError("release and acknowledgement disagree")
        if (
            list((d / "runtime").iterdir())
            or not json.loads((d / "final").read_text())["empty"]
        ):
            raise ValueError("uncollected runtime")
        counts["saved" if sent else "withheld"] += 1
        if case in ("exit0", "exit42"):
            result = dict(
                pair.split("=", 1) for pair in (d / "result").read_text().splitlines()
            )
            if result["status"] != case.removeprefix("exit"):
                raise ValueError("wrong short-job result")
            counts[case] += 1
    if counts != Counter(saved=1100, withheld=500, exit0=100, exit42=100):
        raise ValueError("unexpected release matrix")
    return dict(counts)


if __name__ == "__main__":
    print(json.dumps(audit(Path(sys.argv[1])), sort_keys=True))
