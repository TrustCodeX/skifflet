# ADR 0013 · Reconcile local intent with durable per-invocation evidence

**Status** Proposed · **Date** 2026-12-27

## Context

[ADR 0005](0005-recovery.md) requires the same answer after a controller
crash, a lost start reply or collection of a short-lived unit. A database
transaction cannot atomically cover systemd, filesystem changes and an OCI
start. A writer that waits for the controller could lose the only exit
evidence while the controller is offline.

## Decision under review

### Keep the controller's state on one host

Evaluate SQLite on a private, persistent local filesystem. Use one controller
writer, short [transactions](https://www.sqlite.org/lang_transaction.html),
foreign keys enabled and an initial rollback journal configuration of
`journal_mode=DELETE` and [`synchronous=EXTRA`](https://www.sqlite.org/pragma.html#pragma_synchronous).
Check the effective settings on open. Keep the database, journal and evidence
outside all workload mounts. The following are logical records.

| Record | Identity and invariant |
| --- | --- |
| Service declaration | Trust domain, environment, namespace, name and immutable revision with Interfaces and Dependencies. |
| Workload | Stable replica ID, Service key, desired state and generation. Serialize mutations per replica. |
| Invocation | Unique attempt ID, request key, revision, bundle digest, boot ID, deterministic unit, reserved Instance ID and requested action. |
| Creation | One confirmed binding of Instance to invocation, manager invocation ID, host process start time, PID and cgroup. Only this binding exposes an Instance. |
| Startup decision | One immutable release or cancellation claim for the invocation. Preserve the original boot-relative deadline separately from execution evidence. |
| Lifecycle event | Invocation, source, unique event key and observation time. Preserve source order and boot identity. |
| Exit result | At most one canonical result per invocation, with attribution, code or signal when available and a link to creation if confirmed. |
| Cleanup | Pending, in progress or complete, with owned resources and the last error. Preserve the exit result across retries. |

Commit intent before asking the manager to start anything. Scope a client
request key to the local caller and workload. An identical retry returns
the existing attempt. Reject reuse with changed input. A deliberate new run
requires a fresh key and a resolved previous attempt for that replica.
Keep [mutation receipts](0022-local-api-and-cli.md#identify-the-target-and-the-retry)
through cleanup. A receipt acknowledges intent. Only the canonical result
can establish an observed exit.

Track observed progress from requested through creating, created, starting,
running, stopping and exited. A fast exit may skip an observed running state.
A confirmed setup failure can end the attempt without an Instance. Track
desired state, readiness, evidence freshness and cleanup separately. Keep an
unknown outcome explicit. Quarantine ownership conflicts and block replacement.

For the [OCI handoff](0011-process-ownership-and-lifecycle.md#outcome),
record manager acceptance, start intent, observed release or execution,
and stop requests as separate events when known. An active unit can still
contain a waiting init. A saved `running` state can outlive the process.
Neither observation alone resolves a race between stop and release. On
recovery preserve the original startup deadline across retries and reject
late actions targeting a different attempt.

### Extend the ledger for future projects

The [Compose lifecycle](0029-compose-project-lifecycle.md) needs durable
records above the invocation. Keep the native receipt model for each
action and link child actions to their parent project operation.

| Record | Identity and invariant |
| --- | --- |
| Project operation | Authenticated caller, scoped project, request key, normalized input revision and action receipts. Preserve partial progress on retry. |
| Container generation | Immutable object ID, replica slot, admitted revision, resolved image, root and mount references. Preserve across process restarts. Allocate a new object on recreation. |
| Resource reference | Object ID, generation, owner, driver and pending or confirmed references. A name alone cannot authorize deletion. |
| Live attachment | Container generation, invocation and binding ID. Reconcile mounts, DNS and published ports against observed ownership before cleanup. |

Persist references for stopped containers separately from live bindings.
A stale cleanup must never remove the current generation's resources.
These records describe a future extension to the fixed-bundle trial.

### Let evidence outlive the unit

Before launch, publish an immutable, minimal invocation descriptor for the
trusted helpers. The launcher writes creation and handoff evidence. A bounded
`ExecStopPost` action writes termination evidence even if the controller is
down or its database is locked. Both use a private per-invocation directory
and independent record names. No helper needs a database write lock.

Write a complete versioned record to a new file in the destination directory,
[flush the file](https://man7.org/linux/man-pages/man2/fsync.2.html),
[publish without replacement](https://man7.org/linux/man-pages/man2/rename.2.html)
and flush the directory. Persist newly created parent directories as well.
Ignore incomplete temporary files. Validate identities and contents before
import. Accept an identical duplicate once and quarantine conflicting evidence.
Bound space and retry time. Reserve space for admitted attempts and stop new
admissions on storage failure. A full disk can still lose a result.

### Recover across each external action

1. Subscribe to manager changes, enumerate owned units and reconcile queued
   changes with durable evidence. Read current state again before acting.
2. Match the boot, unit, manager invocation and creation identity. Resume
   observation of a live match. Never replay an ambiguous launch or signal a
   bare PID. Keep missing results unknown after unit collection.
3. Import events and the unique result in one transaction. A crash before
   commit leaves the evidence for replay. After commit a retry is harmless.
   Preserve late evidence for the original invocation only.
4. After a recorded outcome, recheck ownership and absence of live descendants
   before [cleanup](0012-cgroup-ownership.md). The manager can collect a unit
   while cleanup is pending. Retain evidence through verified cleanup and
   apply a separate retention policy to historical records.
5. On a new boot, preserve completed results and mark unresolved old attempts
   interrupted with unknown status. Require explicit review before replacement.

### Extend the ledger to project operations

The [reconciliation proposal](0058-project-reconciliation.md) adds
project revisions, per-service actions and durable resource reservations
above these invocation records. Require a supported schema and verified
installation identity before resuming the writer. A change of boot
invalidates live evidence independently of a change of schema.

## Alternatives and consequences

A single database shared by all helpers simplifies querying but ties exit
capture to lock availability. Files alone require rebuilding indexes and
uniqueness checks. The split adds import and retention work. Keep the
evidence format independently readable if storage changes.

## Validation and rejection criteria

Test a crash on both sides of each commit, publication and removal. Include
a locked database, full disk, interrupted write, conflicting duplicate, PID
reuse and reboot. Recover the exit-42 job exactly once after unit collection
under normal storage conditions. In injected failures expose every gap.
Reject invented results, duplicate execution, lost confirmed bindings or
cleanup that changes another attempt.

## Outcome

Open for review. [Stage 3](../../experiments/stage3/results/README.md)
recovered all 200 results with a separate database per trial. Two additional
conflicting results entered quarantine. Withholding an evidence file
tested absence during import. Actual storage exhaustion remains open.
The [stage 4 reboot](../../experiments/stage4/results/README.md#controlled-shutdown-and-reboot)
used a standalone driver. Repeat these cases with the
[integrated ledger](0020-integrated-rust-engine.md).
