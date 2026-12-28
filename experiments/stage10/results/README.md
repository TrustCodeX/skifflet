# Stage 10 results · Local catalog and caller impact

On 2026-12-28 one controlled series completed on a disposable Debian 13.8
amd64 guest with four vCPUs, 8 GiB of memory, Linux 6.12, systemd 257 and
unified cgroup v2. The opt-in Rust build used the [stage 9 engine](../../stage9/README.md)
and an isolated Python reader. The [installed manifest](trial.sha256)
identifies the reviewed binary, fixtures, reader and driver.

## One lifecycle in four reader conditions

Each mode used a fresh ledger. One launcher failed before creation, one
job exited 42 and two replicas ran concurrently. Killing and restarting
the controller preserved both bindings. Replacing one replica changed
its invocation and Instance while keeping the same workload slot. The
other replica retained its process and Instance. Both then stopped.

| Reader | Offers accepted | Read during trace | Offers lost | Fresh snapshots after trace |
| --- | ---: | ---: | ---: | ---: |
| Disabled | 0 | 0 | 0 | 0 |
| Online | 9 | 9 | 0 | 0 |
| Disconnected after the fourth checkpoint | 4 | 4 | 5 | 1 |
| Stalled with a 4 KiB pipe | 4 | 0 | 5 | 1 |

The [audited matrix](trace.csv) covers 36 checkpoints, 20 attempts and
16 confirmed OCI Instances. All 20 attempts resolved and their runtime
directories were emptied. Each failed setup remained visible without an
Instance. No reader had to acknowledge a start, stop or cleanup. A full
pipe rejected five offers while the lifecycle continued. Both interrupted
modes received the terminal history on a new channel.

At the replacement checkpoint the CLI reported two live checkout replicas,
the same optional status dependency in both directions and unknown caller
impact. It listed the two departing replicas without inventing readiness,
listening addresses or successful traffic.

## What a simulated drain changes

The CLI ran the [23 synthetic scenarios](../../stage7/results/README.md)
with its controller stopped. All 92 caller rows, including before and after
candidate sets, reproduced the [reference CSV](../../stage7/results/impact.csv)
byte for byte. No live traffic crossed hosts.

| Caller | Baseline after draining B | Evidence |
| --- | --- | --- |
| A | Reduced redundancy | Two addresses for C count as one eligible Instance. |
| D | Blocked | Authorization denies D's alternative through C. |
| E | Unknown | The last observation of E's path to C expired. |

In the gateway case A also becomes blocked. Its remaining route to C
traverses B. Separate regressions remove C's charge readiness observation
and then supply an explicit negative result. A is unknown in the first
case and blocked in the second under complete coverage.

## Evidence and limits

The [auditor](../audit.py) compared stopped ledgers, receipts, independent
exit and launch records, resource settings, reader output, CLI queries and
the reference matrix. Two passes yielded identical aggregate bytes. The
[offline checks](../test_catalog.py) also exercise the legacy adapter,
conflicting bindings, lease expiry, stale removals, scope denial, history
limits and malformed input.

This series measures correctness at selected checkpoints. It does not
measure query latency, continuous exporter cost, reporter recovery across
guest boots or durable collector history. A new local reader depends on
the complete bounded history in its snapshot. Live multi-host validation
requires a separately approved experiment.
