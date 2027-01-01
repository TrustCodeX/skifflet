"""Run once with private channel and hypervisor adapters. No network defaults."""

import base64
import json
import os
import secrets
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from orders import Sequencer, Store, check, digest


def token():
    return secrets.token_hex(16)


class Peer:
    def __init__(self, node, run, exchange):
        self.node = node
        self.run = run
        self.exchange = exchange
        self.boot = ""
        self.info = None
        self.blocked = False
        self.errors = 0

    def call(self, *args):
        if self.blocked:
            raise OSError("channel withheld")
        nonce = token()
        raw = json.dumps(
            [self.run, self.node, nonce, self.boot, args], separators=(",", ":")
        ).encode()
        try:
            response = self.exchange(base64.b64encode(raw).decode())
        except OSError:
            self.errors += 1
            raise
        echo, result = json.loads(response)
        check(echo == nonce, "response binding")
        return result

    def identify(self, revision):
        previous = self.info
        info = self.call("hello")
        check(info["body"] == "a-static" and info["revision"] == revision, "identity")
        if previous:
            for field in ["boot", "invocation", "instance"]:
                check(info[field] != previous[field], "stale owner")
            for field in ["generation", "engine", "revision"]:
                check(info[field] == previous[field], "installation drift")
        self.boot = info["boot"]
        self.info = info


def rejected(expected, fn, *args):
    try:
        fn(*args)
    except ValueError as error:
        check(str(error) == expected, "unexpected refusal")
        return
    raise ValueError("accepted invalid operation")


def controls(s):
    db = s.journal
    first = s.elect("A")
    s.sync("B", first)
    key, body = token(), token()
    # Drop the first successful response before client receipt storage.
    s.order(key, body)
    check(len(db.rows()) == 1, "lost reply")
    entry = s.order(key, body)
    check(db.rows() == [entry], "duplicate effect")
    rejected("key conflict", s.order, key, token())
    db.db.execute("PRAGMA query_only=ON")
    try:
        s.order(token(), token())
    except sqlite3.OperationalError as error:
        check("readonly" in str(error), "unexpected storage failure")
    else:
        raise ValueError("journal bypass")
    finally:
        db.db.execute("PRAGMA query_only=OFF")
    check(db.rows() == [entry], "write without journal")
    s.peers["A"].blocked = True
    second = s.order(token(), token())
    s.peers["A"].blocked = False
    check(db.grant()[1] == "B" and db.rows() == [entry, second], "partition")
    rejected("stale grant", s.submit, first, token(), token())
    s.sync("A", db.grant())
    check(s.peers["A"].call("fence", first) == "stale grant", "former writer")
    check(s.order(key, body) == entry, "duplicate on alternate")
    s.elect("A")
    s.sync("B", db.grant())
    return [entry, second]


def exercise(path, peers, revision, control, record):
    """control waits for power-off or boot initiation on a separate channel."""
    for peer in peers.values():
        peer.identify(revision)
    for field in ["boot", "engine", "instance", "invocation"]:
        check(peers["A"].info[field] != peers["B"].info[field], "shared identity")
    check(peers["A"].run == peers["B"].run, "scope")
    journal = Store(Path(path) / "journal.db", peers["A"].run, "journal", True)
    s = Sequencer(journal, peers)
    accepted = []
    with (Path(path) / "receipts.jsonl").open("x") as receipts:

        def retain(entry):
            print(json.dumps(entry), file=receipts, flush=True)
            os.fsync(receipts.fileno())
            accepted.append(entry)

        for entry in controls(s):
            retain(entry)
        record({"event": "controls", "count": len(accepted)})
        for target, survivor in [("A", "B"), ("B", "A")]:
            grant = journal.grant()
            check(grant[1] == target and s.ready == {"A", "B"}, "not paired")
            previous = peers[target].boot
            faults = sum(p.errors for p in peers.values())
            base = time.monotonic()
            wall = time.time()

            def elapsed(base=base, wall=wall):
                t = time.monotonic() - base
                check(abs(time.time() - wall - t) < 1, "clock gap")
                return round(t * 1000)

            def mark(kind, target=target, **extra):
                record(dict(event=kind, target=target, ms=elapsed(), **extra))

            def order(seq, issued):
                key, body = token(), token()
                before = journal.grant()
                try:
                    entry = s.order(key, body)
                except OSError:
                    mark("unavailable", seq=seq)
                    raise
                check(entry[:2] == [key, body], "wrong receipt")
                retain(entry)
                after = journal.grant()
                mark(
                    "ack",
                    seq=seq,
                    issued=issued,
                    writer=after[1],
                    epoch=after[0],
                    changed=before != after,
                    count=len(accepted),
                )
                check(elapsed() - issued < 15000, "late acknowledgment")

            with (
                ThreadPoolExecutor(max_workers=1) as writes,
                ThreadPoolExecutor(max_workers=1) as hardware,
            ):
                pending = []
                action = None
                phase = "paired"
                off = None
                for seq in range(250):
                    time.sleep(max(0, base + seq - time.monotonic()))
                    issued = elapsed()
                    check(abs(issued - seq * 1000) < 500, "client cadence")
                    for result in pending:
                        if result.done():
                            result.result()
                    if action and action.done():
                        confirmed = action.result()
                        if phase == "cut":
                            off = confirmed
                            phase = "alone"
                        else:
                            phase = "returning"
                        action = None
                    if phase == "paired" and seq == 5:
                        check(
                            all(r.done() for r in pending) and journal.grant() == grant,
                            "inactive target",
                        )
                        mark("cut")
                        phase = "cut"
                        action = hardware.submit(
                            power, control, target, "off", mark, elapsed
                        )
                    if phase == "alone" and issued - off >= 35000:
                        check(journal.grant()[1] == survivor, "no promotion")
                        mark("restart")
                        phase = "starting"
                        action = hardware.submit(
                            power, control, target, "boot", mark, elapsed
                        )
                    if phase == "returning":
                        lookup = hardware.submit(
                            wait_for_guest, peers[target], revision
                        )
                        phase = "waiting"
                    if phase == "waiting" and lookup.done():
                        lookup.result()
                        check(peers[target].boot != previous, "old boot")
                        phase = "syncing"
                        pending.append(
                            writes.submit(rejoin, s, target, grant, accepted, mark)
                        )
                        rejoined = seq
                    pending.append(writes.submit(order, seq, issued))
                    if phase == "syncing" and seq >= rejoined + 5:
                        break
                else:
                    raise ValueError("missing rejoin")
                for result in pending:
                    result.result()
            for n, p in peers.items():
                check(
                    p.call("status")
                    == [len(accepted), digest(accepted), journal.grant()],
                    "final mismatch",
                )
                check(p.call("hello") == p.info, "deployment drift")
                check(s.floor[n] == len(accepted), "unverified tail")
            check(journal.rows() == accepted, "journal mismatch")
            mark(
                "equal",
                count=len(accepted),
                errors=sum(p.errors for p in peers.values()) - faults,
            )
    return accepted


def power(control, node, kind, mark, elapsed):
    control(node, kind)
    t = elapsed()
    mark(kind)
    return t


def rejoin(s, node, old, accepted, mark):
    peer = s.peers[node]
    status = peer.call("status")
    size = s.verify(node, status)
    check(size < len(accepted), "missing outage backlog")
    mark("prefix", size=size, total=len(accepted))
    grant = s.journal.grant()
    check(grant[1] != node and grant[0] > old[0], "authority")
    rejected("stale grant", s.submit, old, token(), token())
    s.sync(node, grant)
    check(peer.call("fence", old) in ("stale grant", "wrong boot"), "old grant")
    check(peer.call("status") == [len(accepted), digest(accepted), grant], "divergence")
    check(s.order(*accepted[0][:2]) == accepted[0], "cross-epoch retry")
    mark("caught", count=len(accepted))


def wait_for_guest(peer, revision):
    for _ in range(300):
        try:
            peer.identify(revision)
            return
        except OSError:
            time.sleep(0.4)
    raise TimeoutError("no guest")
