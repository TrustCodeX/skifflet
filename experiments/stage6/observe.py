"""Allowlisted, point-in-time observations for the fixed local trial."""
import json
import os
import time


def check(ok, why):
    if not ok:
        raise ValueError(why)


def snapshot(db, active, sequence, boot):
    # The controller has already reconciled the live set. Release the read cursor
    # before any export. No DB or manager handle crosses the reader boundary.
    check(not db.in_transaction, "uncommitted source")
    rows = db.execute("""SELECT token,intent,result,clean,instance,pid,start,manager
        FROM attempts LEFT JOIN bindings USING(token) ORDER BY attempts.rowid LIMIT 6""").fetchall()
    check(len(rows) <= 5, "unexpected trial size")
    live = {}
    attempts = []
    for token, raw, result, clean, instance, pid, start, manager in rows:
        intent = json.loads(raw)
        check(intent["invocation"] == token and intent["boot"] == boot
              and intent["unit"] == f"skifflet-{token}.service", "intent mismatch")
        code = None
        if instance is not None:
            check(instance == intent["reserved_instance"] and pid and start and manager, "binding mismatch")
        if result is not None:
            exit = json.loads(result)
            check(clean == 1 and exit["invocation"] == token and exit["boot"] == boot and
                  exit["writer"] == f"0::/skifflet.slice/{intent['unit']}/.control", "unverified exit")
            outcome = (exit["result"], exit["kind"], exit["status"])
            if instance is None:
                # Only the audited, deliberate pre-creation failure has this meaning.
                check(intent.get("case") == "before" and outcome == ("signal", "killed", "KILL"),
                      "unconfirmed creation")
                state = "creation_failed"
            else:
                check(exit["manager"] == manager and outcome in
                      (("exit-code", "exited", "42"), ("success", "exited", "0")), "wrong exit")
                state = "exited"
                code = int(exit["status"])
        else:
            check(instance and not clean, "unresolved attempt")
            live[token] = [pid, manager, instance]
            state = "running"
        attempts.append(dict(service=intent["service"], revision=intent["revision"],
                             workload=intent["workload"], invocation=token, instance=instance,
                             state=state, exit_code=code))
    check(live == active, "unreconciled live set")
    return dict(version=1, sequence=sequence, as_of_ns=time.time_ns(), attempts=attempts)


def offer(fd, frame):
    """One atomic write or discard. No acknowledgements, retries or pending deltas."""
    if fd is None:
        return False
    data = (json.dumps(frame, separators=(",", ":")) + "\n").encode()
    if len(data) > 4096:
        return False
    try:
        return os.write(fd, data) == len(data)
    except OSError:
        return False
