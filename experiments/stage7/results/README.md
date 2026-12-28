# Stage 7 results · A single drain has different effects by caller

On 2026-12-28 the [offline replay](../README.md) ran on a Debian 13.8
amd64 guest with Linux 6.12.122, systemd 257.13 and Python 3.13.5.
All 22 tests passed. The 23 synthetic scenarios produced
[92 caller assessments](impact.csv) identical byte for byte to the
independent run on macOS. The seven hosts in the model were simulated.

## Proposed drain of B

Both payment replicas were ready. Only the evidence for C differed by
checkout caller. The table shows the primary dependency for each operation.
The question mark marks an unresolved path.

| Caller | Operation | Before | After | Why |
| --- | --- | --- | --- | --- |
| A | checkout.place_order | B, C | C | A has a recent successful call to C. Losing B reduces redundancy. |
| D | checkout.place_order | B | None | Policy denies D access to C. New payment requests are blocked. |
| E | checkout.place_order | B, C? | C? | The last success is 30 seconds old. Its 20-second validity has expired. |
| S | store.buy | A, D | A | Checkout A can still charge. D loses payments and E is denied to S. |

No result guarantees sufficient capacity. The model makes no prediction
about in-flight requests. A separate operation, checkout.browse, has no
payment dependency.

## What changed the answer

| Cases | Observation |
| --- | --- |
| `second-drain` | With B already draining, draining C blocks A. D was already blocked. |
| `fresh-e`, `denied-e` | A verified path changes E to reduced redundancy. An explicit denial changes E to blocked. |
| `unready`, `cache-drain` | A passing health check cannot override an unready charge Interface. Losing only the cache leaves payments reachable with possible degradation and a declared bypass. |
| `lost-b`, `lost-both` | Missing reports preserve last known placement. Losing both leaves availability unknown. |
| `expired-host`, `expired-path` | A loses its confirmed alternative when either the host lease or the path observation expires, for different reasons. |
| `gateway` | When both of A's paths depend on a gateway on B, losing B also removes the route to C. A and S are blocked. |
| `opaque`, `incomplete` | An unattributed proxy success and missing path coverage each prevent a definitive outage claim for D. |
| `duplicate`, `gap`, `resync` | The duplicate fails to extend C's lease. A sequence gap requires a fresh snapshot, which restores C once. |
| `replacement`, `reverified` | A late removal cannot retire C's replacement. Reused addresses carry no proof until a new check succeeds. |
| `missing-map`, `cycle` | Missing mappings and dependency cycles leave the store's affected path unknown. |
| `trace-loss` | A's observed-only risk call keeps its last-seen time and missing coverage flag. It adds no requirement. |
| `disconnected`, `reconnected` | All callers become unknown on disconnect. Fresh snapshots restore the original answers without duplicates. |

## Evidence boundary

The transient reader verified an unprivileged identity, an empty capability
bounding set, a read-only input directory and denied Unix, IPv4 and IPv6 socket
creation. It could not read the private evidence directories or manager
control paths. Guest route tables, policy rules and the trial workload unit
inventory matched before and after execution. No real request or drain ran.

The [input hashes](trial.sha256) cover the guest scripts and tests.
The full CSV has SHA-256
`0976548ecda50808febe4f7994bae12cb87f1f776615887e3e80e75c4ae54372`.
The matching outputs demonstrate repeatability of the model on two
systems. Real multi-host behavior still requires a separate experiment.
