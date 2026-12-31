# Gateway 0.39.0-dev.1 validation

[ADR 0081](../../docs/adr/0081-independent-rust-gateway.md) separates
the reference edge from a temporary Rust consumer. The synthetic workload
is the [two-replica HTTP pilot](../../experiments/catalog-balancer/README.md).

The subsequent [persistent handoff and relay drills](persistent.md) cover
the serving listener. The observations below describe the earlier trial.

## Isolated tests

Use the [build instructions](../../gateway/README.md) with a trusted
local checkout. Six Rust unit tests passed. They cover configuration,
scope, expiry, replay, conflicting cursors, retirement and unknown health.
Formatting and Clippy with warnings denied passed. Both the development
and optimized binaries passed the loopback exercise on the development
host. Two independent test relays required client certificates and
used disposable server certificates.

The gateway excluded a relay with the wrong TLS name, initially returned
503 before qualification, rejected POST and an unmapped path, and alternated
six valid reads. A wrong responder identity caused one retry through the
other peer. Losing both peers returned 503. After recovery both qualified
again. A failed health probe then left only the healthy route eligible.

## Parallel comparison

Run only in a separately authorized private test environment with two
enrolled relays, the native publishers and a healthy reference edge.
Keep the serving listener at 127.0.0.1:18081. Use the matching synthetic
image digest and relay inventory in the gateway configuration. Bind the
shadow to 127.0.0.1:18082 with the local route /pulse. Verify the binary
hash, baseline service invocation, both eligible peers and the free
shadow port before starting.

Launch the release binary in an unprivileged temporary systemd service
with DynamicUser, no capabilities, NoNewPrivileges, read-only system
paths, private devices and temporary storage, IPv4 only and a loopback
listener. Grant only loopback and the two authorized relay addresses.
Pass the operator mapping, existing client identity and trusted public
relay certificates through LoadCredential. Do not export the private key.
Set CPUQuota to 50%, MemoryMax to 128 MiB, TasksMax to 8, RuntimeMaxSec
to 150 seconds and TimeoutStopSec to 5 seconds. Arrange cleanup even if
the comparison fails.

From the edge host run `python3 -I compare.py`. This sends independent
synthetic GETs through the shadow. It reads the reference catalog locally.
It neither redirects existing requests nor triggers failures. Stop the
temporary unit immediately after collecting counters. Check removal of
the shadow listener and credential mount. Verify the same reference
service invocation and two eligible peers. Remove only verified staging
files. Keep the comparison interval in the private measurement log.

## Observations

The Linux amd64 trial used a separate loopback port for 26 seconds.
The comparison began about one second after startup and lasted 24.15
seconds. The first qualified pair was observed 4.51 seconds after the
comparison began. This is a polling observation, not a startup benchmark.

| Observation | Result |
| --- | --- |
| Matching service, interface, eligibility, instance and revision views | 49 of 49 |
| Additional accepted reports between first and last comparison | 6 |
| Successful synthetic reads through Rust | 24 of 24 |
| Distribution | 12 on A, 12 on B, alternating |
| Completed HTTP probes at status read | 5 on A, 5 on B |
| Failed probes, retries and unavailable responses | 0 each |
| Prometheus health, request and error samples | Matched local status |
| Temporary service cgroup peak memory | 2,260,992 bytes |
| Temporary service cgroup cumulative CPU time at sampling | 0.423 seconds |

The 49 comparisons include one initial match and two reads bracketing
each synthetic request. Local receiver revision counters are independent.
The two implementations agreed on all compared fields while both paths
were healthy. The reference invocation remained unchanged. The temporary
port and credentials were absent after the test.

The trial did not interrupt a deployed relay or workload. Failure behavior
was exercised only in isolation. No production cutover, persistent gateway
installation, arbitrary HTTP forwarding, capacity comparison or high
availability claim follows from this sample. The reference edge retains
its single point of failure.
