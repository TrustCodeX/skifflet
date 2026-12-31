"""Compare a qualified shadow gateway to the private reference without rerouting traffic."""
import http.client
import json
import time

REFERENCE, SHADOW = 18081, 18082


def check(condition, label):
    if not condition:
        raise RuntimeError(label)


def get(port, path):
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        client.request("GET", path)
        reply = client.getresponse()
        raw = reply.read(16385)
        check(reply.status == 200 and len(raw) <= 16384, "invalid local response")
        return raw.decode() if path == "/metrics" else json.loads(raw)
    finally:
        client.close()


def compare():
    reference = get(REFERENCE, "/catalog")
    shadow = get(SHADOW, "/catalog")
    check(reference["eligible"] == ["A", "B"], "reference lost a replica")
    for field in ("service", "interface", "eligible", "sources"):
        check(reference[field] == shadow[field], f"mismatch in {field}")
    return shadow["revision"]


def run():
    start = time.monotonic()
    stop = start + 35
    while time.monotonic() < stop:
        try:
            doc = get(SHADOW, "/catalog")
        except ConnectionRefusedError:
            time.sleep(.25)
            continue
        if doc["eligible"] == ["A", "B"]:
            break
        time.sleep(.5)
    else:
        raise RuntimeError("shadow admission timed out")
    warmup = time.monotonic() - start
    first = compare()
    served = []
    for _ in range(24):
        compare()
        body = get(SHADOW, "/pulse")
        served.append(body["node"])
        last = compare()
        time.sleep(.75)
    check(last > first, "no new reports")
    check("".join(served) in ("AB" * 12, "BA" * 12), "unexpected distribution")
    status = get(SHADOW, "/status")
    metrics = get(SHADOW, "/metrics").splitlines()
    check(status["unavailable"] == status["retries"] == 0, "unexpected retry or failure")
    checks = {}
    for name in ("A", "B"):
        s = status["nodes"][name]
        check(s["checks"] >= 2 and s["eligible"], "probe qualification failed")
        check(s["requests"] == 12 and s["errors"] == s["failed_checks"] == 0, "request failed")
        checks[name] = s["checks"]
        for metric, value in (("healthy", 1), ("requests", 12), ("errors", 0)):
            check(f'pulse_ha_{metric}{{node="{name}"}} {value}' in metrics, "metric mismatch")
    print(json.dumps(dict(qualified_seconds=round(warmup, 2), comparisons=49,
                          successful=len(served), distribution="".join(served),
                          checks=checks, accepted_updates=last-first, retries=status["retries"],
                          unavailable=status["unavailable"], elapsed=round(time.monotonic()-start, 2))))


if __name__ == "__main__":
    run()
