# ADR 0005 · Reconcile by invocation and preserve exit evidence

**Status** Proposed · **Date** 2026-12-27

## Context

The controller may stop between recording a request and receiving its result.
A process may also exit while the controller is offline. A transient unit can
disappear before the controller reconnects. Looking up a PID or replaying the
last start request can affect an unrelated process or launch a duplicate.

## Decision under review

Use the [Service key](0008-live-service-catalog.md#service-model) for logical
identity. Give each desired replica its own stable workload ID so that two
replicas of one Service can run concurrently. Serialize operations per workload.
Give each start attempt an independent, never-reused Skifflet invocation ID.

| When | Durable local evidence |
| --- | --- |
| Before requesting a start | Service key, declaration revision, workload ID, desired state, invocation ID, bundle identity and deterministic unit name |
| On creation | Instance ID bound to that invocation, host boot ID and systemd invocation identity when available |
| On exit | Result linked to the attempt and to its Instance if one was created |

The creation path must leave enough evidence to recover the same Instance ID
even if the controller misses the event. One option is to reserve the ID
before launch and expose it only after creation is confirmed. A reservation
alone leaves creation unconfirmed. Keep secrets and environment values out
of the record.

Treat manager events as hints to reconcile. On startup, subscribe and enumerate
owned units, then reconcile the snapshot and queued changes. Re-read the
manager state before any destructive action. Never target a bare PID.

| Observed after reconnect | Action |
| --- | --- |
| Matching invocation active, release uncertain | Preserve the original Instance and the startup deadline. Reconcile the same attempt without repeating OCI start. |
| Matching workload executing | Resume observation with the original Instance ID, process and logs. |
| Start request timed out | Query the original unit and operation. Resolve any client retry against the same attempt. |
| Matching invocation completed | Save the result exactly once, then retry any unfinished cleanup. |
| Missing unit and missing result | Report an unknown outcome. Keep the evidence and require investigation before replacement. |
| Unexpected identity or conflicting owners | Quarantine the record. Leave the process untouched. |
| Host boot ID changed | Close unresolved attempts as interrupted with unknown exit status. Never reuse a pre-boot PID. |

After local reconciliation, a future reporter can publish a fresh snapshot.
A delayed exit for an older Instance cannot withdraw a replacement's endpoints,
even when it reuses the same address. Keep the Interface and Dependency
declarations at their recorded revision for historical queries. A catalog
lease expiring supplies no local evidence of process exit.

## Exit evidence

Evaluate a short-lived `ExecStopPost` action for each unit. It would persist
the manager's service result, exit kind, exit code or signal, timestamps and
invocation identifiers independently of the controller. The manager
[documents these values](https://man7.org/linux/man-pages/man5/systemd.exec.5.html)
with conditions on availability. A launcher failure, failed start, signal,
timeout and application exit are separate outcomes.

In [stage 1](0011-process-ownership-and-lifecycle.md#launcher-loss-before-oci-start),
systemd reported `timeout` and SIGKILL both for a waiting init and for
an application ignoring SIGTERM. Keep the manager result even if the
launch phase is unknown. Record a pre-start cancellation only when the
evidence confirms cancellation prevented release. Missing output alone
cannot establish that fact.

An absent status stays unknown. Logs are useful for diagnosis but cannot
substitute for an exit result. Detect write failures and incomplete records.
Exercise the interval between result persistence and resource removal.

Cleanup must tolerate repeated calls and remove only resources owned by the
completed attempt. Confirm no live process remains before removing its mounts,
runtime directory or delegated cgroups. Preserve the outcome after cleanup.

For a future [Compose container](0029-compose-project-lifecycle.md#map-project-and-runtime-identity),
ending an invocation releases its live resources. The stopped container
retains its own ID, writable root and volume references. Reconcile the
exact generation before removing a container or freeing a port. A stale
exit cannot retire a replacement's resources.

In all four [direct-stop failures](../../experiments/stage1/results/README.md#the-failure-that-changed-the-experiment),
Youki's saved state still said `running` after the processes disappeared.
Treat this file as a snapshot. Check the matching result, unit, process
identity and cgroup before retrying cleanup. A stale file alone cannot
justify a signal, a forced delete or a replacement.

## Alternatives and consequences

An in-memory event stream is simpler but loses events during downtime.
Polling the service manager alone loses completed transient units. A durable
record adds failure modes such as a full disk and an interrupted write. The
[local storage proposal](0013-local-state-and-reconciliation.md) separates
helper evidence from controller transactions.

## Rejection criteria

A duplicate start, silent loss of a required exit result, cleanup of a newer
invocation or recovery that signals a reused PID blocks acceptance. A safe
unknown outcome is still a failed test when the expected result is known.

## Outcome

[Stage 2](../../experiments/stage2/results/README.md) recovered one known
replica. [Stage 3](../../experiments/stage3/results/README.md) recovered
200 short-job results across retries. Each invocation produced one
canonical exit result. This gives no guarantee about application side effects.
The [local API](0022-local-api-and-cli.md) must preserve this distinction
when requests overlap or the caller loses a response.
