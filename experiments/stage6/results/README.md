# Stage 6 results · Local inventory during replica replacement

On 2026-12-28 the same nine lifecycle checkpoints passed in four modes
on one Debian 13.8 amd64 VM with 4 vCPUs, 8 GiB RAM, kernel 6.12.122 and
systemd 257.13. Each mode ran once with fresh identifiers. The reader saw
every checkpoint while connected. Losing the reader or filling its pipe
left the execution outcomes unchanged.

| Reader condition | Accepted by pipe | Read during trace | Fresh view after trace |
| --- | ---: | ---: | --- |
| Off | 0 | 0 | None requested |
| Online | 9 | 9 | None requested |
| Disconnected after the pair formed | 4 | 4 | Complete |
| Open pipe with no consumer draining it | 5 | 0 | Complete |

Each row in the [checkpoint export](trace.csv) distinguishes acceptance
from actual observation. The undrained 4 KiB pipe dropped the last four
writes. Both reconnections used a new reader and a fresh tenth snapshot
from a reopened ledger after cleanup. Each included the original outcomes
and zero running Instances. No backlog was replayed.

## What the reader observed

1. The deliberate launcher failure occurred before OCI creation. The
   attempt had no Instance. Its reserved ID never appeared in the view.
2. A short job exited with code 42. Its Instance remained in history
   with its explicitly empty contract and no endpoint.
3. Two replicas of one Service ran concurrently. Reopening SQLite and
   reconciling the process evidence preserved both original bindings.
4. One replica exited successfully. Its replacement received a new
   workload, invocation and Instance. The surviving peer kept all three
   IDs. The retired Instance stayed in history.
5. The two remaining replicas stopped cleanly. Each mode ended with five
   resolved attempts, four confirmed Instances and zero live jobs.

The [reader replay](online.jsonl) preserves the order and relationships
from the connected run. The auditor substitutes stable per-attempt IDs
and uses each sequence number as the timestamp placeholder. The
[reproduction guide](../README.md#try-the-recorded-inventory) explains
how to inspect the replacement in the terminal.

## Checks and limitations

The audit checked 20 attempts and 16 confirmed executions against the
private intents, bindings, original manager and process identities,
independent exit records and cleanup. All 15 projected snapshots,
including the two fresh views, matched the expected revisions and
identities. No endpoints were published. Each mode used at most two
concurrent fixed OCI workloads with the existing private namespaces,
64 MiB, 32 tasks and half a CPU per workload. The workload cgroup tree
was empty afterward. The [installed input manifest](trial.sha256) has
SHA-256 `3f27d6cb06fdb198bd6a8f63596be9605ac3622ceb91157136031522be476fee`.

The first empty reader probe failed during namespace setup when the
entire `/run` directory was hidden. Restricting the manager socket,
D-Bus directory and private evidence paths individually let the probe
start. The dynamic user verified that Unix, IPv4 and IPv6 socket creation
were denied. The failed probe launched no application.

Two long clock readouts preceded the experiment on this boot. This
correctness check makes no timing comparison. The driver recorded the
same checkpoints even with reporting disabled. Reopening a database
does not simulate controller death. The stalled case models a consumer
that never drains a bounded pipe. It does not measure reader latency.
The declarations are fixed examples. Interface readiness, reachability,
actual calls, cross-host leases and drain impact remain untested.
