# ADR 0098 · Qualify file-backed ext4 for delegated managed state

**Status** Proposed · **Date** 2027-01-02

## Context

A single-disk node may lack free partitions. [Managed boot](0096-managed-boot.md)
binds a guest, filesystem, state directory inode and policy. The device
check in [site.rs](../../crates/engine/src/hub/site.rs) compares the device
behind a filesystem UUID with the state directory and excludes the root
device. A loop device can satisfy that comparison even when the backing
file shares storage with the OS. A copied filesystem can preserve both
UUID and inode. Neither value authenticates the file or proves freshness.

## Decision under review

Keep a dedicated partition or logical volume as the reference layout.
Evaluate loop only in an isolated guest with trusted provisioning. Keep
the engine binding and delegated privileges unchanged. The operator owns
the mount chain and excludes guest root compromise, malicious hypervisor
and offline replacement by an administrator from this trial. Treat the
agent and sites as untrusted. They must have no access to the backing
file, loop controls or ledger outside their delegated interface.

Require persistent local ext4, reserved backing space, a private root-owned
directory, a single root-owned regular file, no links or ambiguous device
assignments, and the assigned inner ext4 UUID. Check the backing mount and
file before attaching. Resolve the actual loop association on every boot.
Verify the final bind of the private state subdirectory, mount flags,
owner and mode before starting the controller. Refuse missing, wrong or
ambiguous storage. Never recreate missing state, format on recovery,
fall through to the OS filesystem or silently adopt a new binding.
Keep storage mounted through drain and controller shutdown.

## Alternatives and consequences

A dedicated partition avoids nesting two filesystem journals. A separate
disk may also separate capacity and failure domains. File preallocation
alone cannot protect against outer filesystem exhaustion, quotas, snapshots,
thin provisioning or lost flushes. Monitor both layers. Apply the pull and
snapshot headroom checks independently. Do not lower limits to pass the test.
Rollback means stopping the trial and restoring the original detached media.
Never transplant a managed ledger into a different identity.

## Validation and rejection criteria

Use fresh synthetic state and the same two-project agent flow as the
[managed recovery trial](../qualification/managed-recovery.md). Check
negative mount and access cases before admission. Bound space pressure
to disposable storage. Distinguish operator preflight refusals from engine
refusals. Record which layer was stressed and what remained available.

Require both projects to retain generation, revision, digest, port and HTTP
content across two clean restarts and three virtual power losses without
republishing. Verify clean markers only after orderly shutdown, database
integrity, ownership and failure counters. Stop on an identity mismatch,
unexpected access, unbounded pressure, lost confirmed state or duplicate
instance. Preserve failed results and label unexecuted checks explicitly.

A live guest with a separate outer ext4 cannot establish behavior on a
shared installed root. Cuts after confirmation do not qualify interrupted
writes, physical power failure or durability across all storage stacks.
Production use requires independent review and evidence for the actual
layout, including boot ordering, full root handling and recovery.

## Outcome

Pending review. This proposal grants no production support.
