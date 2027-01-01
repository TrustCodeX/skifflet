"""The process driver observes the client but cannot change its endpoint list."""

import asyncio
import time

from paths import require


def paths(rows):
    return {
        (r["attempts"][-1][0], r["attempts"][-1][1]) for r in rows if r["code"] == 200
    }


def balanced(rows):
    return (
        len(rows) >= 4
        and all(r["up"] == ["A", "B"] for r in rows[-4:])
        and paths(rows[-4:]) == {(n, k) for n in "AB" for k in "AB"}
    )


async def exercise(client, control, record):
    begin = time.monotonic()

    def now():
        return time.monotonic() - begin

    rows = []
    events = []

    def event(n, action, at):
        e = {"node": n, "action": action, "at": at}
        events.append(e)
        record(e)

    async def tick():
        if rows:
            await asyncio.sleep(max(0, 1 + rows[-1]["start"] - now()))
        start = now()
        code, attempts = await client.read()
        latency = now() - start
        probes = await client.probe()
        row = {
            "start": start,
            "latency": latency,
            "code": code,
            "attempts": attempts,
            "probes": probes,
            "up": client.eligible(),
            "end": now(),
        }
        rows.append(row)
        record(row)
        require(code == 200 and latency <= 2.5, "logical read failed or late")

    async def change(n, action, confirmation):
        event(n, action, now())

        async def perform():
            await asyncio.to_thread(control, n, action)
            return now()

        task = asyncio.create_task(perform())
        try:
            while not task.done():
                await tick()
        finally:
            stamp = await task
        event(n, confirmation, stamp)

    for n in "AB":
        other = "B" if n == "A" else "A"
        offset = len(rows)
        for _ in range(10):
            await tick()
            if balanced(rows[offset:]) and client.next == n:
                break
        require(balanced(rows[offset:]), "both gateways must serve both guests")
        await change(n, "kill", "off")
        off = events[-1]["at"]
        first = None
        while True:
            await tick()
            row = rows[-1]
            if first is None:
                require(row["end"] - off <= 5, "withdrawal deadline")
                if row["up"] == [other]:
                    first = row["end"]
            else:
                require(row["up"] == [other], "survivor lost")
                if row["start"] - first >= 31:
                    break
        await change(n, "restart", "started")
        start = events[-2]["at"]
        while True:
            await tick()
            require(now() - start <= 60, "recovery deadline")
            if balanced(rows):
                break
        event(n, "balanced", now())
    return audit(rows, events)


def audit(rows, events):
    require(len(events) == 10 and rows, "incomplete")
    previous = None
    counts = {"A": 0, "B": 0}
    retries = 0
    streak = {"A": 2, "B": 2}
    for row in rows:
        start, end = row["start"], row["end"]
        require(
            0 <= start < end and 0 < row["latency"] <= min(2.5, end - start), "clock"
        )
        if previous:
            require(previous["end"] <= start <= previous["start"] + 3, "gap")
        previous = row
        tries = row["attempts"]
        require(
            row["code"] == 200
            and 1 <= len(tries) <= 2
            and len({a[0] for a in tries}) == len(tries),
            "accounting",
        )
        require(sum(a[2] for a in tries) <= row["latency"] + 1e-6, "duration")
        for i, (n, result, elapsed) in enumerate(tries):
            require(
                n in streak and streak[n] == 2 and elapsed > 0,
                "unknown or withdrawn path",
            )
            if i == len(tries) - 1:
                require(result in ("A", "B"), "no response")
                counts[n] += 1
            else:
                require(result not in ("A", "B"), "duplicate read")
                retries += 1
                streak[n] = 0
        require(len(row["probes"]) == 2, "checks")
        for n, ok in zip("AB", row["probes"], strict=True):
            require(type(ok) is bool, "probe")
            streak[n] = min(2, streak[n] + 1) if ok else 0
        require(
            row["up"] == [n for n in "AB" if streak[n] == 2], "unearned eligibility"
        )
    lower = -1
    cuts = []
    for i, n in enumerate("AB"):
        other = "B" if n == "A" else "A"
        group = events[5 * i : 5 * i + 5]
        require(
            [(e["node"], e["action"]) for e in group]
            == [(n, a) for a in ("kill", "off", "restart", "started", "balanced")],
            "sequence",
        )
        kill, off, restart, started, end = [e["at"] for e in group]
        require(
            lower < kill < off < restart < started < end and end - restart <= 60,
            "order or recovery",
        )
        phase = [r for r in rows if lower <= r["start"] < end]
        require(balanced([r for r in phase if r["end"] <= kill]), "precondition")
        require(all(other in r["up"] for r in phase), "peer disappeared")
        single = [r for r in phase if off <= r["start"] < restart]
        require(
            single and all(r["attempts"][-1][0] == other for r in single),
            "stopped responder",
        )
        first = next((r["end"] for r in single if r["up"] == [other]), None)
        require(first is not None and first - off <= 5, "late withdrawal")
        window = [r for r in single if r["end"] >= first]
        require(
            len(window) >= 30
            and window[-1]["start"] - first >= 30
            and paths(window) == {(other, "A"), (other, "B")},
            "survivor window",
        )
        require(all(r["up"] == [other] for r in window), "premature return")
        back = [r for r in phase if r["start"] >= started]
        require(balanced(back) and 0 <= end - back[-1]["end"] < 1, "incomplete return")
        admission = next(r["end"] for r in back if n in r["up"])
        cuts.append(
            {
                "lost": n,
                "withdrawal": first - off,
                "reads": len(window),
                "span": window[-1]["start"] - first,
                "admission": admission - restart,
                "balanced": end - restart,
            }
        )
        lower = end
    require(rows[-1]["end"] <= lower, "unaccounted tail")
    return {
        "served": counts,
        "retries": retries,
        "cuts": cuts,
        "max_ms": max(r["latency"] for r in rows) * 1000,
    }
