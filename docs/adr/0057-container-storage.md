# ADR 0057 · Give each container an owned writable layer and explicit mount lifetimes

**Status** Proposed · **Date** 2026-12-30

## Context

The [v0.14 trial](../../validation/v0140/RESULTS.md) preserved a private
`/work` directory across retries and stored PostgreSQL data on a named
volume. That observation cannot establish what happens to an arbitrary
write elsewhere in the root. The [storage model](0027-volumes-and-bind-mounts.md)
also needs to distinguish a retained container from a running process.

## Decision under review

On Linux, let the controller own an immutable storage plan per
[container generation](0029-compose-project-lifecycle.md#map-project-and-runtime-identity).
Use project and object IDs for ownership. Keep the verified image tree
immutable. Allocate a separate writable snapshot when requested. Start
with a bounded private copy on a supported filesystem. Evaluate
[alternative snapshot backends](0026-image-management-and-oci-storage.md)
against the same lifetime tests. Refuse an unsupported filesystem or
insufficient capacity before launch. Never hard-link writable content
into the shared image.

| Object | Stop and start or retry of the same container | Recreate container | Ordinary down |
| --- | --- | --- | --- |
| Private writable root | Keep content and ID | New root from the resolved image | Retire after collection |
| Project named volume | Reattach verified ID | Retain if compatible | Detach and retain |
| Operator bind | Revalidate source and access | Resolve and authorize again | Detach only |
| Bounded tmpfs | Start empty | Start empty | Discard |
| File secret | Revalidate the authorized version | Resolve a new grant | Detach only |

### Admit a complete mount plan

1. Normalize named local volumes, bind mounts and tmpfs to absolute
   container targets. Permit application-selected targets under policy.
   Reject traversal, symlink escapes, duplicate or overlapping targets,
   reserved runtime paths, devices, privileged sockets and any overlap
   with [credential mounts](0054-compose-service-policy.md).
2. Keep the root read-only unless explicitly granted. A read-only root
   can have writable named volumes and tmpfs. Bound snapshot and temporary
   storage, including aggregate demand across projects. Account for
   tmpfs memory against the service. Fail closed on unenforceable limits.
3. Resolve binds from approved engine-host roots with stable handles
   through attachment. Default to read-only. Require a separate, explicit
   grant for a writable subtree. For this profile reject missing sources,
   implicit creation, propagation and remote filesystems. Recheck the
   effective UID, GID and read/write permissions. Never recursively
   change ownership of host data to make a workload start.
4. Serialize initial population of an empty volume from the verified
   image target unless `nocopy` applies. Record completion before release.
   Refuse a second writer in this profile. Keep retained references
   distinct from live mounts. Never publish a partially populated volume.
5. Persist intended object and attachment IDs before mounting. Recheck
   them after interruption. Unmount by invocation and release a root
   only when no live or retained reference remains. Require an explicit
   removal request with expected immutable identity for owned volumes.
   Reject incompatible options and preserve unknown or foreign objects.

Defer anonymous volumes, shared writers, external providers, Mac folder
sharing and destructive bulk removal to independent reviews. Surface
unsupported requests before changing the project.

## Alternatives and consequences

A private copy costs disk and startup time but gives a clear reference
for isolation. Reusing one writable tree across replicas risks corruption.
A mount-only scratch directory misses writes outside its target. If
verification fails, quarantine the affected object and preserve both
the existing data and its receipt for inspection.

## Validation and rejection criteria

Write separate markers outside all mounts, in a named volume, in tmpfs
and in an explicitly authorized disposable bind. Compare the table across
restart, recreation and down followed by a fresh up. Test read-only
denials, unchanged base-image contents, UID mismatch, source substitution,
a second writer, a full filesystem, interrupted population and a stale
removal ID. Repeat with another project using the same volume key.
Reject lost committed data, retained tmpfs, writes through a read-only
mount, changed host ownership, shared root mutations or foreign cleanup.

## Outcome

The [Linux v0.19 preview](../../validation/v0190/README.md) exercises
a bounded subset of this proposal. The decision remains under review.

The guest exercised ext4 copies, retained roots, separate named volumes,
a pinned output directory and bounded tmpfs. See the [interruption
trial](../../validation/v0200/README.md) for incomplete population.
The host filesystem has no workload-specific live block quota.
