"""Read-only checks for the fixed private pilot. Keep reference snapshots private."""
import argparse
import http.client
import json
import sys
import time


def require(value, message):
    if not value:
        raise ValueError(message)


def get(path):
    conn = http.client.HTTPConnection("127.0.0.1", 18081, timeout=3)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        raw = response.read(16385)
        require(response.status == 200 and len(raw) <= 16384, "invalid edge response")
        return raw.decode().splitlines() if path == "/metrics" else json.loads(raw)
    finally:
        conn.close()


def identities(view):
    require(view["service"] == "pulse" and view["interface"] == "http", "scope")
    require(view["eligible"] == ["A", "B"] and set(view["sources"]) == {"A", "B"}, "pair")
    result = {}
    for host, row in view["sources"].items():
        require(row["eligible"] is True and row["membership"] == "ready", "membership")
        require(row["instance"] and row["revision"], "missing identity")
        result[host] = [row["instance"], row["revision"]]
    require(result["A"][0] != result["B"][0], "duplicate instance")
    return result


def qualify(expected):
    actual = identities(get("/catalog"))
    if expected is not None:
        require(actual == expected, "unexpected workload change")
    status = get("/status")
    metrics = get("/metrics")
    for host in ("A", "B"):
        node = status["nodes"][host]
        require(node["streak"] >= 2 and node["eligible"] is True, "probe gate")
        require(f'pulse_ha_healthy{{node="{host}"}} 1' in metrics, "health metric")
    replies = "".join(get("/pulse")["node"] for _ in range(6))
    require(replies in ("ABABAB", "BABABA"), "expected round robin")
    require(actual == identities(get("/catalog")), "unstable identity")
    return actual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("capture", "check"))
    args = parser.parse_args()
    if args.action == "capture":
        print(json.dumps(qualify(None)))
        return
    expected = json.load(sys.stdin)
    deadline = time.monotonic() + 30
    while True:
        try:
            view = get("/catalog")
            if view.get("eligible") == ["A", "B"]:
                break
        except (OSError, http.client.HTTPException):
            pass
        require(time.monotonic() < deadline, "admission timed out")
        time.sleep(.25)
    print("pair_ready_ns", time.time_ns(), flush=True)
    qualify(expected)
    print("qualified_ns", time.time_ns(), flush=True)


if __name__ == "__main__":
    main()
