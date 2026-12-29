# ADR 0039 · Pull reviewed roots locally and supervise Alpine sleep inside its namespace

**Status** Proposed · **Date** 2026-12-28

## Context

The [first Linux preview](../../validation/v020/RESULTS.md) installed both
roots before the controller started. It could neither pull an absent image
nor demonstrate offline reuse after a cold pull. Both explicit stops of
BusyBox sleep required SIGKILL. Linux gives [namespace PID 1](https://man7.org/linux/man-pages/man7/pid_namespaces.7.html)
special signal semantics. Waiting longer cannot install a missing handler.

## Decision under review

Keep the [image boundary](0026-image-management-and-oci-storage.md) separate
from the [host supervisor](0011-process-ownership-and-lifecycle.md). The
controller selects immutable content. Only the reviewed sleep command adds
a process to its invocation. Never modify the cached image to install init.

### Admit a local pull

- Start with an empty private store on the disposable Debian amd64 profile.
  Accept only the reviewed [official images](../../crates/engine/images.json)
  by local alias or matching manifest digest qualified by image name.
  Reject mutable tags, arbitrary URLs, overrides and unknown repositories.
  A missing local image must not trigger an implicit network request.
- Through the [local API](0034-public-api-and-rust-client.md), let a cold
  pull schedule a bounded worker without blocking reconciliation. Coalesce
  duplicate pulls. Poll independently of client lifetime. Fetch and unpack
  as an unprivileged identity, outside the runtime and workload namespaces.
  Use verified HTTPS, an ephemeral public pull token and restricted redirects.
  Never forward the token to the blob host or expose it in logs.
- Verify the pinned manifest, configuration, compressed layer, diff ID
  and normalized tree. Publish only a complete, controller-owned directory
  keyed by manifest digest via a same-filesystem rename. Ignore unpublished
  staging data after interruption. Revalidate hits and fail closed on drift.
  Keep committed content across restarts. No eviction, writable snapshots,
  multi-layer support, private registry credentials or general tag resolver.

### Handle a stop without a host shim

Run a static Rust init as namespace PID 1 only for the reviewed eight-second
sleep. Keep the existing unprivileged identity, offline namespaces, read-only
root and cgroup budget for both processes together. Grant only the additional
syscalls needed by that profile. Bind init to the reviewed engine deployment
and verify it again at release.

Keep systemd as the sole host signal owner. Init must handle TERM, forward it
only to its one fixed child, reap that child and report the observed status.
A successful handled stop requires evidence of forwarding and collection.
Distinguish init's exit from the child's signal. Never infer a clean stop
from a receipt. Preserve [mixed termination](https://man7.org/linux/man-pages/man5/systemd.kill.5.html)
and the existing forced-stop deadline if the process fails to cooperate.
Keep direct execution for hello-world and the other Alpine commands.

## Alternatives and consequences

Bundled roots simplify startup but require redistribution for every image.
Online resolution at start couples recovery to registry availability.
The local store adds disk and integrity checks. An init for every workload
would change process identity and exit reporting even for short jobs.
Restrict the extra process and policy to sleep. Keep the prior development
ledger and binaries separate for comparison and recovery.

## Validation and rejection criteria

Begin empty, reject unreviewed references, pull both pins and check hot
reuse after controller restart without fetching. Verify that incomplete or
corrupt content cannot be listed as valid or started. Run the original
jobs, observe the parent and child, let one sleep finish and request an
early stop of another. Require the same invocation across controller
restart, a child status for both paths, no timeout on the handled stop and
no remaining processes, units or cgroups after cleanup.

Reject privilege expansion outside the selected profile, unverified cache
admission, implicit network access, a signal to another invocation, invented
exit evidence or a dependency on Desktop, Docker or a persistent host shim.

## Outcome

Open for review. This proposal grants no release or general image support.
