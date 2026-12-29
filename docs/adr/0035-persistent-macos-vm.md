# ADR 0035 · Manage a persistent Linux guest on Apple silicon

**Status** Proposed · **Date** 2026-12-28

## Context

The [disposable guest](0015-macos-linux-guest.md) ends with its owner.
A developer who starts a database from one terminal needs to reach it
from another, close both and find the data after a Mac restart. Persistence
adds durable identity, host access and failure cases absent from the
[interactive shell](0018-macos-interactive-shell.md).

## Decision under review

Start with one explicitly selected, per-user ARM64 guest on Apple silicon.
Use Apple's [Virtualization framework](https://developer.apple.com/documentation/virtualization).
Run the [Linux engine](0033-product-architecture.md) under guest systemd.
Qualify the ARM64 build and isolation profile independently of amd64.
Keep the existing disposable commands available as a separate test profile.

### Own the VM independently of Desktop

- An unprivileged local manager serializes create, start, status, stop and
  recovery. Lock the VM identity and disk exclusively. Concurrent starts
  must join one operation or report a conflict. No automatic boot on login.
- Verify the kernel and boot image before attaching a private, size-limited
  data disk. Persist the ledger, image store, container roots and named
  volumes there. Bind the disk to its engine identity and schema. Reject a
  missing, mismatched or incompatible disk without creating empty state.
- Report VM boot, authenticated engine readiness and completed recovery
  separately. Quitting Desktop or a terminal leaves the manager running.
  On explicit shutdown, report affected workloads, stop within a deadline,
  flush state and await guest shutdown. Report an incomplete stop. Require
  separate confirmation for forced termination or deletion of durable data.
- After sleep, manager failure or host reboot, invalidate stale sessions and
  port reservations. Verify exclusive ownership before reopening a disk.
  Reconcile recorded attempts on the next explicit start. A surviving
  container record does not prove its old process survived a guest reboot.

### Constrain host integration

Expose a private per-user endpoint for VM operations. For engine requests,
use a dedicated [guest channel](https://developer.apple.com/documentation/virtualization/vzvirtiosocketdevice)
with mutual authentication bound to the verified guest and current boot.
Bind the host peer to a restricted guest principal. Enforce the
[API contract](0034-public-api-and-rust-client.md) at both boundaries.
Fail closed on replay or identity mismatch. Never forward the raw controller
socket, SSH agent, Docker socket or host credentials.

Start without shares, egress or published ports. Negotiate each integration
separately. Grant only selected [directories](0027-volumes-and-bind-mounts.md)
with explicit access modes. Reject path escapes and unsupported permission
semantics. Reserve each [host binding](0028-networking-and-ports.md) before
reporting success. Begin with explicit loopback addresses. Release only
owned listeners on failure or stop. Keep image retrieval separate from
workload egress.

## Alternatives and consequences

A VM per command minimizes retained state but prevents shared services.
A persistent guest consumes idle memory and requires disk recovery.
Measure both costs. If recovery fails, preserve the disk for inspection
and offer the disposable profile without attaching that disk.

## Validation and rejection criteria

From two terminals race startup, close Desktop, write a synthetic record
to a named volume and restart the guest. Verify one manager, one disk
writer, the same engine identity, a fresh boot epoch and the original
record. Repeat after sleep and simulated manager loss. Test a full disk,
a foreign image, a stale session, a revoked share and a busy loopback
port. Reject silent reset, leaked access, duplicate execution or a claim
of readiness before reconciliation.

## Outcome

Open for review. The [Mac results](../../experiments/macos/results/README.md)
cover disposable sessions only. Persistent guests and host grants require
separate approval and qualification.
