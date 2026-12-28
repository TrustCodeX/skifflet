"""Guest verification entry point. No controller imports or deployment actions."""
import errno
import os
from pathlib import Path
import socket
import sys
import unittest


def verify_isolation():
    status = Path("/proc/self/status").read_text()
    if (os.getuid() == 0 or "NoNewPrivs:\t1\n" not in status or
            "CapBnd:\t0000000000000000\n" not in status or os.access(".", os.W_OK)):
        raise RuntimeError("guest replay needs an unprivileged, read-only unit")
    for name in ("/var/lib/skifflet-stage1", "/var/lib/skifflet-stage6", "/run/systemd/private", "/run/dbus"):
        if os.access(name, os.R_OK):
            raise RuntimeError("control or evidence path visible")
    for family in (socket.AF_UNIX, socket.AF_INET, socket.AF_INET6):
        try:
            with socket.socket(family):
                raise RuntimeError("socket creation allowed")
        except OSError as error:
            if error.errno != errno.EPERM:
                raise
    print("Verified isolated reader and socket denial", file=sys.stderr)


if __name__ == "__main__":
    verify_isolation()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import replay

    suite = unittest.defaultTestLoader.discover(str(Path(__file__).resolve().parent))
    if not unittest.TextTestRunner().run(suite).wasSuccessful():
        raise SystemExit(1)
    replay.matrix(sys.stdout)
