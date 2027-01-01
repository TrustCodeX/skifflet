# Persistent synthetic orders through two guest outages

**2027-01-01 · [ADR 0092](../../../docs/adr/0092-replicated-orders.md) · Private laboratory**

Each surviving guest took over writes automatically. Both guests
converged to the same 145 orders and 145 pending notification events.
This result requires an available third machine with the full durable
journal and the sole client admission path. [Customer use remains
blocked](../acceptance.md).

## What the client observed

An outside harness issued a new logical order every second during
each fault window. Two control orders preceded 143 timed orders. Every
timed request completed within the 15-second deadline, including the
two requests that changed writers. The sequencer retried the same key
on the survivor. No operator selected the new writer.

| Active guest cut | A | B |
| --- | ---: | ---: |
| Surviving writer | B | A |
| Timed logical orders | 68 | 75 |
| New orders issued and acknowledged entirely while alone | 35 | 35 |
| First new acknowledgment after confirmed power loss | 845 ms | 478 ms |
| Longest logical request | 1,341 ms | 2,148 ms |
| Largest interval between acknowledgments | 2,191 ms | 3,028 ms |
| Orders verified on returning disk before replay | 8 | 76 |
| Missing records applied in sequence | 56 | 63 |
| Time from restart request to verified convergence | 22,060 ms | 29,840 ms |
| Equal orders on all stores at end of window | 70 | 145 |

The first-response interval starts when the observer received independent
hypervisor confirmation of power loss. It includes waiting for the next
scheduled request and persisting its external receipt. Recovery includes
boot and the live site check. Catch-up can queue client requests behind
replication. The three-second gap during the second window matters even
though all logical requests completed. This is a short, low-rate sample
without a latency guarantee.

## Evidence and failure controls

- Two independent Paçoca guests ran the same verified static revision
  under Skifflet. Each had one vCPU, 768 MiB RAM and an existing 3 GiB
  disk. The host-side guards sampled at least 5,191 MiB and 25,916 MiB
  available respectively. Guest internet access and public routes were
  absent. A separate guest process handled synthetic orders over private
  serial links. The static workload had no access to the databases.
- Before timing, the harness discarded a successful response and retried
  the same key. It checked the resulting single order and event, rejected
  conflicting payload reuse, made the journal read-only and required
  refusal, then withheld one channel at the client adapter. A subsequent
  promotion rejected the previous grant. This control was an injected
  communication failure. Both later cuts used real virtual power loss.
- Request keys and pending event IDs stayed stable on retry. Each store
  committed the order and event together. The observer recorded 50 and
  66 unavailable transport calls respectively. These include probes while
  the guest was starting and failed calls during handoff. They are
  distinct from logical order failures.
- The journal selected epochs 3, 4 and 5 during the measured sequence.
  Each rejoin verified a fresh boot, invocation and instance with the
  previous installation, generation and revision. The returning store
  matched the expected ordered prefix before repair. The previous grant
  could not submit an order. Each recovered guest remained a mirror
  until the current writer failed.
- After each window the harness compared the digest of every ordered
  key, payload, receipt and outbox ID on both guests with the retained
  receipts and journal. A separate read-only check reopened the journal,
  passed SQLite integrity and foreign key checks and matched every
  retained receipt in order. All 145 keys, receipt IDs and event IDs
  were unique in their respective columns.
- Both guests were powered off. Disk identity, media, serial and network
  settings were checked against the original configuration. Temporary
  media and helpers were removed. Private evidence and trial databases
  were retained.

## Replay and limits

Run `python3 -B audit.py` and `python3 -B -m unittest` in this directory.
[Measurements](measurements.jsonl) use relative milliseconds from the
start of each window. Counts accumulate across windows. A change flag
records internal promotion. The public replay checks cadence, deadlines,
writer epochs, isolated coverage and reconciliation counts. Private
payloads, host identities, logs and client records are excluded. Replay
cannot independently establish physical events or authenticate receipts.

This [experiment](README.md) tests the platform data contract with one
serialized issuer. It does not add general volume replication to Skifflet.
Loss of the external journal, competing coordinators, physical host
loss, public write routing, backup recovery, real mail delivery,
multi-tenant isolation and production throughput remain unqualified.
