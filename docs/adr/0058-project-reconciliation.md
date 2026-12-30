# ADR 0058 · Reconcile project revisions across updates, controller loss and reboot

**Status** Proposed · **Date** 2026-12-30

## Context

The [v0.12 trial](../../validation/v0120/RESULTS.md) closed a publication
after controller loss. The [billing trial](../../validation/v0150/RESULTS.md)
proved persistence across orderly recreation. Neither exercise updates a
running application in place or establishes recovery across a guest reboot.
A developer needs to change one service without losing another's data.

## Decision under review

Use the [local ledger](0013-local-state-and-reconciliation.md) as the
durable record of desired state, observed evidence and unfinished work.
Keep one writer. Separate the project revision from each service revision.
Preserve the [identity and reservation rules](0055-concurrent-compose-projects.md)
through updates. The catalog consumes committed observations and never
authorizes a repair.

### Reconcile only the affected services

Compare canonical effective settings, platform digest, command, identity,
public environment, authorized secret versions, probe definition,
resources, [attachments](0056-project-network-policy.md) and
[mounts](0057-container-storage.md). Track dependency ordering and policy
authorization separately. Reordering equivalent YAML must not recreate
a service. A provider change alone cannot imply a consumer restart.

| Request | Effect after authorization |
| --- | --- |
| Replay with the same key and input | Return the original operation and its progress, even after another revision |
| New `up` with equivalent settings | Reuse verified running containers and start eligible stopped ones |
| `restart` | Start a new invocation with the existing container settings and writable root |
| `up` with a changed service | Replace only affected containers and explicitly requested dependents, preserving compatible volumes |
| `stop` or `down` | Persist operator intent before signaling. Stop retains containers. Down retires owned containers and releases scoped resources |

1. Validate the whole requested revision, expected generation and
   resource availability before disturbing the current project. Show
   reuse, replacement, interruption and retained data in the plan.
   Reject incompatible storage changes requiring migration.
2. Commit operation and action IDs, prerequisites and expected owners.
   Recheck before each effect. Serialize conflicting updates. Never
   hold a database transaction while waiting for external work.
3. Stop the old writer before transferring a volume or exclusive listener.
   Allow a visible service interruption. Apply current health gates and
   [startup cancellation](0021-startup-cancellation-and-deadline.md) to
   each fresh invocation. Persist observed completion separately.
4. Report partial failure per service. Preserve unaffected containers
   and committed writes. A previous revision may be reapplied only with
   compatible data, verified inputs and fresh authorization. Never
   describe a reverse deployment as rollback of database writes.

For example, changing only an API image leaves the proxy, cache and
database containers in place. Record the API replacement and hold its
route until the new backend is verified. If the new API cannot become
ready, show the failed action, the prior revision and the current
container IDs. A subsequent `up` with a fresh key must plan from those
observations, even if the original client disappeared.

### Recover without guessing

On the same boot, compare the durable identity with manager invocation,
process start evidence, cgroup, mounts, DNS and publication ownership.
Adopt only a verified match. A lost route must be reported unavailable
until revalidated. Never duplicate a live process to repair its listener.

After a boot change, invalidate old process identities, boot-relative
deadlines and health observations. Preserve unknown exits as unknown.
Rebuild only confirmed owned resources. Check current grants and secret
availability before restart. Honor recorded manual stops. Default to
manual recovery. Automatic recovery requires an explicit boot policy,
remaining retry budget and unambiguous prior ownership. A missing secret,
conflicting port, uncertain exit or unverified volume blocks the affected
action and remains visible for operator resolution.

Use a stable private state location per installation and an explicit
schema version independent of the executable version. Under exclusive
access, verify compatibility and a restorable backup before migration.
Test restoration with the matching binary and separately protected
application data. Refuse a newer unsupported schema without writing.
Never auto-adopt a preview directory or the [published alpha](0031-linux-alpha-package.md).

## Alternatives and consequences

A project-wide teardown simplifies planning but interrupts unrelated
services. Blind replay after a crash can duplicate a writer. Resumable
actions cost more durable metadata and require operation-level diagnostics.
Pause conflicting work if evidence is incomplete. Keep inspection and
verified safe shutdown available.

## Validation and rejection criteria

Use the [four-service comparison](0038-docker-conformance.md#four-service-comparison)
with another project running independently. Verify a no-op update,
a single API change, a failed health gate and a deliberate restart.
Interrupt the controller before and after a reservation, process start,
volume transfer and receipt commit. Retry each key. After a separately
approved guest reboot verify manual stops, eligible recovery, a missing
secret and the previous committed total. Test migration and restore on
copies. Reject duplicate writers, stale readiness, automatic adoption,
silent partial success, cross-project disruption or loss of committed data.

## Outcome

The [Linux v0.20 preview](../../validation/v0200/README.md) exercises
a bounded subset of this proposal. The decision remains under review.

The development controller supports changes within a fixed graph.
Service correction is explicit. The boot and schema exercises used
private copies. Real reboot, automatic recovery and upgrade from a
previous distribution remain unverified.
