# ADR 0027 · Preserve data across container replacement and project teardown

**Status** Proposed · **Date** 2026-12-28

## Context

In the [counter project](0025-compose-compatibility.md#first-acceptance-project),
the database outlives any one process. Its writable image layer can vanish
on recreation. The database files must survive. A name in another project
or a host directory may refer to data Skifflet has no authority to delete.

## Decision under review

Model the storage object, the container's mount specification and each live
attachment separately. Resolve [Compose volume declarations](https://docs.docker.com/reference/compose-file/volumes/)
before creating a container. The controller records the scoped project,
resource key, effective name, driver, ownership, immutable object ID and
references. The runtime receives only a validated mount plan.

### Match each mount's lifetime

| Kind | Acquisition and reuse | Removal boundary |
| --- | --- | --- |
| Project named volume | Scope the default name by project. An explicit `name` selects the exact engine name. Reuse a verified compatible object. | Preserve through restart, recreation and ordinary `down`. Explicit volume removal requires ownership and no remaining references. |
| External volume | Resolve an existing object by name and verify access. Refuse a missing object. | Release attachments only. Even `down --volumes` must preserve it. |
| Anonymous volume | Allocate a distinct ID. Remember the association across restart and ordinary recreation. Honor explicit renewal. | Ordinary teardown leaves the object. A later fresh `up` cannot infer its old attachment by name. |
| Bind mount | Resolve an authorized source on the engine host. Record the actual source identity and mode. | Detach only. Never recursively clean or remove the source. |
| Temporary filesystem | Apply supported size, mode and mount restrictions per execution. | Discard contents when the mount ends. |

The [Docker volume model](https://docs.docker.com/engine/storage/volumes/)
and [Compose teardown rules](https://docs.docker.com/reference/cli/docker/compose/down/)
are the reference. Start with the local driver. Treat driver options and
external providers as individual capabilities. An explicit name, matching
label or location under a project directory grants no ownership. Report
collisions and incompatible options before changing a mount.

### Attach and recover safely

1. Resolve short and long syntax, targets, read-only mode, subpaths and
   propagation using the selected profile. Check overlapping targets and
   effective access before preparing the bundle. Reject unsupported flags.
2. For a new or empty volume, honor population from the image target and
   `nocopy`. Serialize first use, preserve supported ownership and mode,
   and record completion before sharing the attachment. Quarantine an
   interrupted copy. Never overwrite existing user data on retry.
3. Persist the container reference before mounting. Bind the live attachment
   to an exact invocation. After a crash reconcile both mount and object
   identities. Stopping the process releases the live mount while a stopped
   container can still reference the volume.
4. Make destructive operations explicit in the [project plan](0029-compose-project-lifecycle.md).
   Recheck ownership, pending reservations and all references under a
   resource lock. Refuse deletion on uncertainty, stale generation or
   concurrent use. Cleanup of runtime state never implies volume deletion.

### Bind mounts are host access

Follow [engine-host path semantics](https://docs.docker.com/engine/storage/bind-mounts/).
Resolve relative sources from the applicable Compose base. Permit only
operator-approved roots and access modes. Validate with stable filesystem
handles through attachment. Reject source replacement, escapes, privileged
sockets, engine state and disallowed propagation. Test missing-source
creation for short syntax separately from `bind.create_host_path: false`.
If a required creation or write is forbidden, fail before changes.

A path on macOS needs its own file-sharing and permission model. Never
expose a Mac folder implicitly. Moving a Compose project between engines
requires explicit backup, restore and verification of data. Keep each
engine's private storage layout inaccessible to the other.

### Qualify storage by lifetime

The [PostgreSQL trial](../../validation/v0140/RESULTS.md) establishes
retention for a mounted working directory. Use the
[container storage proposal](0057-container-storage.md) to test writes
outside that mount, bounded tmpfs and explicitly writable binds. A pass
for one target cannot qualify arbitrary paths or shared writers.

## Alternatives and consequences

Treating every mount as a bind reduces bookkeeping but loses volume
ownership, population and lifetime rules. Delegating to another engine
would couple teardown to its availability. Persistent references add
reconciliation work. On failure preserve the data, block affected changes
and report the unresolved object for operator review.

## Validation and rejection criteria

Write a sentinel, recreate the container, interrupt cleanup, restart the
controller and compare `down` followed by `up` on both engines. Exercise
shared readers, read-only writes, explicit names, simultaneous first use,
anonymous renewal, copy suppression and missing sources. In a separate
disposable fixture test `down --volumes` alongside an external volume and
an unrelated project. Reject data loss, accidental adoption, broader
access, duplicate population or deletion of any unowned object.

## Outcome

Open for review. The [Linux fixture policy](0006-isolation.md) still
excludes persistent data and host bind mounts.
