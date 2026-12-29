"""Run once inside the guest's limited importer window."""

import sys
from pathlib import Path

BIN = Path("/opt/skifflet-v0140")
sys.path.insert(0, str(BIN))
import guest as g

PG = "postgres@sha256:a21b89cba8b1d2fde2c32d6bf5b50d540ab370ac05e93dfc63ad36a8893341ae"


def main():
    g.check_guest()
    g.idle()
    assert not g.STATE.exists()
    g.start(True)
    try:
        receipt = g.cli("pull", PG)
        assert not receipt["cached"] and receipt["digest"] == PG.split("@")[1]
        info = g.cli("image", "inspect", PG)
        assert len(info["layers"]) == 10 and info["compressed_layer_bytes"] == 119000345
        print("Verified PostgreSQL 16 Alpine amd64 with ten compressed layers")
    finally:
        g.stop()


if __name__ == "__main__":
    main()
