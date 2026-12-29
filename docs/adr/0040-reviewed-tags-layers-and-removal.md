# ADR 0040 · Resolve reviewed tags, apply OCI layers and retire idle images

**Status** Proposed · **Date** 2026-12-29

## Context

[ADR 0039](0039-reviewed-pulls-and-namespace-init.md) tested two immutable
single-layer images. A tag can move while a container still needs its old
root. A completed invocation may still own files until cleanup finishes.
This experiment addresses those cases within the
[image lifecycle](0026-image-management-and-oci-storage.md).

## Decision under review

Keep the prior preview intact. Use a separate store and ledger, with a
single controller serializing publication, admission and removal.

### Tag lookup and execution

- Restrict explicit tag pulls to reviewed public Docker Hub library names
  and tags. The unprivileged worker requests a bounded
  [OCI index](https://github.com/opencontainers/image-spec/blob/v1.1.1/image-index.md)
  over HTTPS. Require one matching Linux amd64 descriptor and compare its
  media type, size and digest with the reviewed child manifest. Reject
  ambiguous, missing or changed targets. Updating a pin needs review.
- A tag pull must refresh resolution even on a cache hit. Do not silently
  substitute old data after a lookup failure. Retain the last successfully
  published local binding. Bare aliases and matching digest references
  keep their previous offline behavior. Run only from local content and
  record the immutable revision. Recovery and receipt replay never contact
  a registry. Share compatible in-flight pulls and reject conflicting ones.

### Layer application

Verify every compressed descriptor and corresponding uncompressed diff ID
in manifest order. Bound layer count, bytes, entries and depth. Apply
[OCI changesets](https://github.com/opencontainers/image-spec/blob/v1.1.1/layer.md#applying-changesets)
in a private staging area. Apply whiteouts and opaque markers to inherited
entries before installing same-layer additions. Replace non-directories
and merge directories. Reject traversal, writes through symlinks, unsupported
metadata and special files. Materialize only the normalized result.
Verify the final tree against the reviewed digest before publication.

Keep the existing offline, unprivileged, read-only profiles and budgets
of two simultaneous jobs, 64 MiB and 32 tasks per job. A new Alpine-based
image may execute only a fixed, reviewed command. Keep registry credentials
and network access out of all workloads.

### Removal

Use one private directory per reviewed manifest, one allowed tag per
repository and no cross-image blob sharing. Expose removal through the
local API and CLI. An alias, matching digest or bound tag identifies the
whole local image. Refuse removal during pull, while any attempt is
unresolved, or until every referencing invocation has finished cleanup.
There is no force option. Recheck content before retiring it with an
atomic rename. A crash may leave private staging or retired bytes outside
inventory. Preserve receipts, audit history, other images and all earlier
stores. Never reconstruct an arbitrary filesystem path from a client string.

## Alternatives and consequences

Unrestricted mutable tags would admit unreviewed code. Separate tag
records and a shared blob pool would allow richer untagging and deduplication
but require additional reference tracking across manifests. This trial
trades disk space for independent removal. A failed refresh remains
visible to its caller even when a prior local binding is usable offline.

## Validation and rejection criteria

Start empty, resolve a real multi-platform tag, check ordered layers,
whiteouts, moved tags, platform mismatch, corruption and offline restart.
Exercise removal while pulling, running, stopped and cleaned. Verify
surviving images, replay and re-pull. Reject stale success, partial roots,
unreviewed execution, removal of referenced content or an implicit fetch.

## Outcome

Open for review. This experiment does not qualify arbitrary tags, general
OCI compatibility, shared garbage collection or production upgrades.
