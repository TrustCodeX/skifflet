# ADR 0005 · Reconcile by invocation and preserve exit evidence

**Status** Proposed · **Date** 2026-12-27

## Context

The controller may stop between recording a request and receiving its result.
A process may also exit while the controller is offline. A transient unit can
disappear before the controller reconnects. Looking up a PID or replaying the
last start request can affect an unrelated process or launch a duplicate.

## Decision under review

Give each workload a stable ID. Give every start attempt an independent,
never-reused invocation ID. Serialize operations for a workload. Record the
desired state, invocation ID, bundle identity and deterministic unit name
durably before requesting a start. Record the boot ID and systemd invocation
identity when observed. Keep secrets and environment values out of this record.

Treat manager events as hints to reconcile. On startup, subscribe and enumerate
owned units, then reconcile the snapshot and queued changes. Re-read the
manager state before any destructive action. Never target a bare PID.

| Observed after reconnect | Action |
| --- | --- |
| Matching invocation still active | Reattach observation, preserve the existing process and logs. |
| Start request timed out | Query the same unit and operation before retrying. Block a second start while ownership is uncertain. |
| Matching invocation completed | Save the result exactly once, then retry any unfinished cleanup. |
| Missing unit and missing result | Report an unknown outcome. Keep the evidence and require investigation before replacement. |
| Unexpected identity or conflicting owners | Quarantine the record. Leave the process untouched. |
| Host boot ID changed | Close unresolved attempts as interrupted with unknown exit status. Never reuse a pre-boot PID. |

## Exit evidence

Evaluate a short-lived `ExecStopPost` action for each unit. It would persist
the manager's service result, exit kind, exit code or signal, timestamps and
invocation identifiers independently of the controller. The manager
[documents these values](https://man7.org/linux/man-pages/man5/systemd.exec.5.html)
with conditions on availability. A launcher failure, failed start, signal,
timeout and application exit are separate outcomes.

An absent status stays unknown. Logs are useful for diagnosis but cannot
substitute for an exit result. Detect write failures and incomplete records.
Exercise the interval between result persistence and resource removal.

Cleanup must tolerate repeated calls and remove only resources owned by the
completed attempt. Confirm no live process remains before removing its mounts,
runtime directory or delegated cgroups. Preserve the outcome after cleanup.

## Alternatives and consequences

An in-memory event stream is simpler but loses events during downtime.
Polling the service manager alone loses completed transient units. A durable
record adds failure modes such as a full disk and an interrupted write. The
storage format remains open until we can test these failure modes.

## Rejection criteria

A duplicate start, silent loss of a required exit result, cleanup of a newer
invocation or recovery that signals a reused PID blocks acceptance. A safe
unknown outcome is still a failed test when the expected result is known.
