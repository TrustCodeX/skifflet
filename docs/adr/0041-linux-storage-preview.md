# ADR 0041 · Separate local volume, writable root and bind lifetimes

**Status** Proposed · **Date** 2026-12-29

## Context

The [reviewed image preview](0040-reviewed-tags-layers-and-removal.md)
can retire an image after all referencing attempts are clean. Its immutable
image files may be hard-linked into several bundles. Making those links
writable would risk changing cached content. A named volume must outlive
its first container. A host bind always belongs to the operator.

This proposal narrows [ADR 0027](0027-volumes-and-bind-mounts.md) to one
Linux storage trial. It leaves the earlier read-only profiles and their
ledgers intact.

## Decision under review

Use a fresh deployment, private socket and private state on a disposable
Linux amd64 guest. Import the reviewed Alpine content offline and verify
it again. The controller alone resolves storage and commits intent.
The CLI may select a reviewed storage profile and a local volume identity.
It cannot supply an OCI document, arbitrary host path, mount options or
a shell program.

| Object | Identity and permissions | After container cleanup |
| --- | --- | --- |
| Named volume | Controller-issued immutable ID, scoped name, local driver and independently verified data directory. Only the data directory is mounted. | Retain object and contents until an explicit, unreferenced removal. |
| Writable root | A private copy per invocation. No writable link to image files. Give the workload ownership only of a designated scratch directory. | Discard the private tree. A new invocation begins from the verified image. |
| Read-only bind | One operator-provisioned guest directory with a fixed synthetic input, outside engine state. | Detach and preserve the directory and file. The engine never deletes either. |

Keep ordinary invocations read-only. Limit the storage trial to reviewed,
non-interactive jobs as UID/GID 65532 with no capabilities, no new privileges,
separate network and mount namespaces, 64 MiB and 32 tasks per job, at
most two active jobs. Keep the existing startup and termination guards.
Exclude network access, host credentials, shared Mac paths, arbitrary
host directories, other filesystems, guest reboot and package publication.

### Acquire and release

1. Expose named volume creation, listing, inspection and explicit removal
   through the private API. Resolve names under one local operator scope.
   Bound the count and validate names. Never derive a trusted object ID from
   the requested name. A repeated create may reuse a verified object. An
   unknown directory or unexpected owner is a conflict.
2. Persist the object identity and access mode with the admitted invocation
   before handing off to the launcher. Replays use the committed identity.
   Recheck the source and the reviewed [OCI configuration](https://github.com/opencontainers/runtime-spec/blob/v1.2.0/config.md)
   before launch. Use fixed, empty mount targets and no initial copy from
   the image. Refuse symlinks, unexpected file types, source substitution
   and writable bind requests. Use private, non-recursive attachments
   with device, execution and set-ID restrictions.
3. A running, stopped, unresolved or partially cleaned invocation retains
   its volume reference. Recover references from durable intent after
   controller restart. On uncertain ownership or incomplete reconciliation,
   block removal and preserve evidence.
4. Require both the expected object ID and name for removal. Under the
   controller's serialization boundary, verify ownership and absence of
   references again. Never force-delete or follow a link. Removal of an
   old ID cannot delete a newly created object with the same name.

## Alternatives and consequences

Full copies consume more disk than an overlay backend but permit a direct
comparison of file identities and content. Keep this trial small. A
general host path resolver would require a larger authorization model.
One synthetic input exercises the [read-only bind boundary](https://docs.docker.com/engine/storage/bind-mounts/)
without granting application-selected paths. Explicit named objects
exercise [volume lifetime](https://docs.docker.com/engine/storage/volumes/)
without granting ownership of unrelated project data.

## Validation and rejection criteria

- Verify that a new volume starts empty. Write a fixed sentinel, collect
  the job, restart the controller and read the same bytes from a fresh
  invocation. Keep the reference while stopped. Reject removal until
  cleanup and verify an unrelated volume remains intact.
- Remove only the trial object by exact identity. Recreate the name and
  prove both a fresh ID and rejection of the stale removal request.
- Write to the private root. Compare its inodes and contents with the image,
  remove it and check that another invocation starts clean.
- Read the synthetic bind and confirm that a write fails at the read-only
  boundary. Preserve source identity and contents. Reject a substituted
  source before admitting a new job.
- Audit the ledger, mount cleanup, processes, cgroups, units and original
  image hashes. Reject unintended mutation, orphaned references, access
  outside the approved roots or an unexplained result.

## Outcome

Open for review. This proposal does not grant general Compose execution,
anonymous or external volume management, shared writers, writable host
binds, arbitrary image execution or production data migration.
