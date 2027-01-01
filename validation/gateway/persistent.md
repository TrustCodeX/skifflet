# Persistent Rust gateway and relay failover

[ADR 0082](../../docs/adr/0082-permanent-private-gateway.md) qualifies
the same Linux amd64 binary as the [parallel comparison](README.md).
The [systemd procedure](../../gateway/systemd/README.md) preserves the
previous Python edge for recovery. Python relays and local catalog
publishers continue to run on the two application hosts.

## Transfer observation

The previous listener passed its integrity and alternating-read checks.
The Rust service took over the same loopback port. The first catalog read
with both eligible replicas was 6.075 seconds after handoff began.
The qualification checks then verified the original instances and service
revisions, two probes per replica, matching health metrics, the listener
owner and six alternating responses before completing the boot change.

This was a cold handoff. No continuous request stream ran during the
change. The exact period of unavailability is unknown. Request counts
below cover only the two subsequent relay drills.

## Repeat on an authorized private trial

1. Confirm both relays, workloads and publishers are active, both paths
   are eligible and the gateway has no pending recovery timer. Verify
   the expected service definitions and hashes. Use a protected directory
   for the raw capture. It contains local instance identities.
2. On the independent edge, start
   `python3 -I failover.py B > relay-B.jsonl` from this directory with a
   restrictive umask. Wait for six alternating successful reads.
3. On the **B relay host only**, arrange an independent local timer to
   start the relay after 24 seconds. Verify the timer before stopping
   that relay. Leave its workload, controller and publisher untouched.
   Check that the relay listener disappears while a direct application
   GET on local loopback still returns the expected node.
4. Verify automatic listener restoration with a new relay invocation,
   unchanged engine, workload, publisher and local probe invocations,
   a successful observer exit, and renewed alternation. If anything
   fails, restore the affected relay and halt before another interruption.
5. Repeat with A only after both paths are healthy. Recheck the gateway
   service, listener, resource limits, metrics and boot entries. The
   observer only reads the existing loopback endpoint. It never stops
   services. Run `python3 -B -m unittest discover -s validation/gateway`
   from the repository root to test the evidence checks offline.

The observer brackets each synthetic read with two inventory queries.
Peer-only counts include a sample only when both queries show exactly
the peer eligible. This includes the readmission delay while a previously
unavailable report is ready again and the caller awaits its second probe.
A relay outage can withdraw a route immediately on connection failure.
It need not wait for a publisher lease to expire.

## Results

| Interrupted relay | HTTP 200 / sampled GETs | Peer-only GETs served by peer | Retries | HTTP 503 | Final eight responses |
| --- | ---: | ---: | ---: | ---: | --- |
| B | 96 / 96 | 68 / 68 | 1 | 0 | BABABABA |
| A | 100 / 100 | 65 / 65 | 1 | 0 | ABABABAB |
| Total | 196 / 196 | 133 / 133 | 2 | 0 | |

Each relay was observed inactive for approximately 26 seconds including
timer and startup overhead. Each interruption produced one backend
request error, one route withdrawal and one successful retry through the
other peer. Direct application reads succeeded during each interruption.
Both original workload instances returned to eligibility. No application,
controller, publisher or local probe restarted. The gateway retained its
original invocation, with both paths healthy and zero unavailable responses.

The final service check showed a dynamic unprivileged user, a half-CPU
quota, a 128 MiB memory limit and a cgroup peak of 2,260,992 bytes.
The Rust edge was active and enabled. The previous Python edge was
inactive and disabled. The previous executable and configuration were
preserved. No host reboot, actual rollback, complete machine outage or
simultaneous loss of both relays was exercised. The independent edge
remains a single point of failure.
