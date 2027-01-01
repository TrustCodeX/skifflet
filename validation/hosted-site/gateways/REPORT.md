# Gateway process failover on two parents

**2027-01-01 UTC · Both directions passed the [ADR 0090](../../../docs/adr/0090-gateway-redundancy.md)
lab criteria.** A participating client completed 96 of 96 logical site
reads across two abrupt process exits. Each outage caused one failed
transport attempt. The client automatically retried each read once
through the other Gateway. It never changed the configured endpoints.

| Process lost | Withdrawal | Survivor reads | Survivor window | Readmission | All four paths restored |
| --- | ---: | ---: | ---: | ---: | ---: |
| A | 0.757 s | 34 | 32.972 s | 7.003 s | 10.037 s |
| B | 0.533 s | 34 | 32.963 s | 7.008 s | 10.014 s |
| Required | ≤ 5 s | ≥ 30 | ≥ 30 s | Fresh checks | ≤ 60 s |

Withdrawal starts at independent exit confirmation and ends at the
first subsequent completed sample with only the surviving path eligible.
The survivor window runs from the end of that sample through the start
of the last read before the restart request. Each survivor served both
unchanged guest owners. Readmission and full rotation are measured from
the driver's restart request. Full rotation requires four consecutive
successful reads covering both guests through both Gateways. Times are
sampled bounds on one monotonic observer clock.

## Client evidence

| Successful reads | Guest A | Guest B | Total |
| --- | ---: | ---: | ---: |
| Gateway A | 24 | 24 | 48 |
| Gateway B | 24 | 24 | 48 |

The observation lasted 95.178 s. Maximum spacing between read starts
was 1.014 s rounded up. Across 98 site attempts, both failed attempts
were connection resets on the terminated path. There were no duplicate
successful reads and no logical failures. Median logical latency was
56.27 ms, nearest-rank p95 was 74.06 ms and maximum was 92.51 ms.
These measurements include private transport and retries. The separate
status probes recorded 39 negative checks per path during loss and
recovery. They do not count as user reads.

Run `python3 -B test_measurements.py` here to replay the
[anonymized trace](measurements.json). Run
`python3 -B -m unittest discover -v` for replay and rejection tests.
For each logical read the attempt tuples contain Gateway, validated
guest or error class, and elapsed seconds. Probe booleans are ordered
A then B. The end time includes probes. Latency covers the logical GET.
The trace preserves the decision sequence and excludes host addresses,
real process and guest identifiers, credentials and raw logs.

## Scope and controls

Two Linux user services ran the same Rust static-lab executable on
distinct physical parents outside their respective Paçoca guests.
The executable SHA-256 was
`d2187dc30d7930bda9f092268f035e85762f21f376addbd40787f2d01f7c2c1b`.
Each invocation was checked against its unit, executable digest,
unprivileged owner and cgroup limits of 0.5 CPU, 128 MiB and 32 tasks.
The driver verified the invocation again and used a pidfd to deliver
SIGKILL and confirm exit. Each replacement had a fresh systemd
invocation. The driver requested the restart after the observation
window. Client withdrawal, retry and readmission were automatic.

Both guests kept the [reviewed static deployment](../failover/REPORT.md).
The two boot records matched the initial and final observer records,
including engine, deployment, invocation and live instance. Neither
guest rebooted during the trial. The minimum observed free host RAM
was 4,969 MiB for A and 25,974 MiB for B. Both guests were then powered
off. Original media assignments were verified. Trial units, credentials,
forwarders and temporary payloads were removed.

The [procedure](README.md) uses one external observer, private relays
and a client that knows two endpoints. A browser with only one public
entry address does not acquire this behavior automatically. This run
did not test physical parent loss, failure of the observer, public
ingress redundancy, automatic process supervision or transactional
writes. The [customer gates](../acceptance.md) remain open.
