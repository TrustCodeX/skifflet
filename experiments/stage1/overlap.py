#!/usr/bin/env python3
"""Fault injection only. Move the real stop request just before the final observer ack."""
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
import uuid
from unittest.mock import patch

# Import only the reviewed, root-owned driver from the same directory under python -I.
source = Path(__file__).resolve().with_name("run.py")
spec = importlib.util.spec_from_file_location("stage1", source)
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)


def force_overlap(series, profile):
    # Interpose at two test-driver boundaries so the exact same systemctl stop happens
    # once, while the launcher still waits. Never change the service, fixture or verdict.
    save, command = driver.save, driver.command
    moved = {}
    token = None

    def hold_ack(path, value):
        nonlocal token
        if path.name == "observed":
            token = path.parent.name
            unit = f"skifflet-{token}.service"
            request = ("systemctl", "--no-block", "stop", unit)
            moved[request] = command(*request)
            deadline = time.monotonic() + 0.6
            while command("systemctl", "show", "-p", "ControlPID", "--value", unit) == "0":
                driver.check(time.monotonic() < deadline, "no stop observer")
            # Leave enough time to take samples. Check actual observations after the run.
            time.sleep(0.05)
            driver.check(not (path.parent / "start").exists(), "premature release")
        save(path, value)

    def reordered_command(*args):
        if args in moved:
            return moved.pop(args)
        return command(*args)

    with patch.object(driver, "save", hold_ack), patch.object(driver, "command", reordered_command):
        row = driver.trial("stop", series, profile)
    driver.check(token and not moved, "stop request order")
    boundary = driver.fields((driver.BASE / token / "stop").read_text())
    driver.check(int(boundary["wait_samples"]) > 0 and boundary["disposition"] == "caught",
                 "overlap not established")
    return row


if __name__ == "__main__":
    os.umask(0o077)
    lock = os.open(driver.BASE, os.O_DIRECTORY)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    profile = driver.preflight()
    driver.check(sys.argv[1:] == [profile[k] for k in ("binary", "fixture", "template", "driver")],
                 "reviewed digest mismatch")
    series = uuid.uuid4().hex
    driver.save(driver.BASE / f"{series}.json",
                dict(**profile, mode="overlap", harness=driver.digest(__file__)))
    print("Overlap series", series, flush=True)
    with (driver.BASE / f"{series}.jsonl").open("x") as log:
        for n in range(100):
            row = force_overlap(series, profile)
            print(json.dumps(row), file=log, flush=True)
            if (n + 1) % 20 == 0:
                print(f"PASS {n+1}/100 overlapping stops", flush=True)
