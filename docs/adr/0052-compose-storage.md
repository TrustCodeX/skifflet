# ADR 0052 · Separate Compose service storage from process attempts

**Status** Proposed · **Date** 2026-12-29

## Context

[Stateful Compose](0051-stateful-compose.md) gives each attempt a fresh
writable copy or a single exclusive SQLite volume. A database and its
client can share an immutable image while requiring distinct services,
different processes and several independent storage lifetimes.
[Image storage](0026-image-management-and-oci-storage.md) and
[mount ownership](0027-volumes-and-bind-mounts.md) describe the intended
behavior. This proposal narrows the first experiment to a Linux guest.

## Decision under review

Keep the controller as the sole owner of reservations and retries. Use
the project generation and service name to identify a logical container.
Resolve a digest to immutable content independently of that identity.
Give every process attempt its own invocation and bundle. An identical
request must replay its existing receipt without duplicating resources.

| Resource | Automatic retry | Ordinary down and fresh up |
| --- | --- | --- |
| Verified image | Recheck immutable identity | Reuse verified local content |
| Private writable state under /work | Retain for the same logical container | Retire after collection and start empty |
| Project volumes | Preserve object IDs and contents | Reattach the same verified objects |
| Operator bind | Recheck the same pinned source | Detach without changing the source |

### Validate the complete mount set

Require a separate operator grant. Start with two named local volumes
and a read-only input bind. Allow multiple mounts on one service. Scope
names to the project and keep an exclusive owner for every writer. Reject
duplicates, shared writers, overlapping destinations, links, source
substitution and unapproved options before releasing any process.
Preflight the complete plan before creating storage. An interrupted
reservation cannot authorize adoption of an unrelated directory.

Resolve the bind against an explicit operator-controlled guest location.
Use read-only, noexec, nodev and nosuid restrictions. Never create a
missing source or clean a bind on teardown. Keep credentials, arbitrary
host paths, engine state and the host network outside this profile.

### Retain only the intended generation

Track the writable state separately from the image and attempt bundle.
Preserve its identity through a bounded on-failure restart after verified
collection. Revalidate the mount plan before reuse. An uncertain exit,
changed identity or lost controller cannot authorize a replacement.
An ordinary down releases the generation and leaves persistent data alone.
Do not reuse a prior generation's private writes on recreation.

Require an explicit name and expected immutable ID to retire a volume.
Check ownership and absence of live or pending references. Refuse
unrecognized data, unsafe links and foreign mounts. Keep PostgreSQL
cluster cleanup separate from normal project teardown.

## Alternatives and consequences

One fresh writable tree per attempt loses local state. One named volume
for all state couples unrelated data and leaks ephemeral files across
recreation. Sharing a writable image would compromise all its consumers.
A dedicated writable area limits what survives a restart and keeps the
verified image independently checkable. Full writable filesystem
semantics, external volumes and arbitrary host sharing need separate review.

## Proposed validation

Use the official PostgreSQL 16 Alpine Linux amd64 image pinned by digest.
Run a database and a billing client using psql with synthetic SQL input.
Constrain both to a private network without egress or published ports.
Use non-root identities, no effective capabilities, private IPC and at
most one CPU, 256 MiB and 64 tasks per service. Bound registry access to
the unprivileged importer for at most 120 seconds. Verify firewall
restoration before execution. Limit imports to 16 layers, 128 MiB
compressed and 384 MiB expanded. Keep previous deployments untouched.

Verify committed invoices through SQL, independent data on both volumes
and a denied write to the bind. Exercise at most two automatic retries.
Check /work continuity across attempts and fresh state after down and up.
Check volume identity, rejected mounts, stale removal IDs, image integrity
and unchanged operator input. Audit the ledger, units, processes, mounts
and network. Limit failure injection and cleanup to identified trial
artifacts after verifying persistence. No reboot, release or package update.

## Outcome

Open for review. This proposal establishes no general Docker Compose
compatibility claim.

The [v0.14 report](../../validation/v0140/RESULTS.md) verified two
named volumes, an immutable input and retention under `/work`.
[ADR 0057](0057-container-storage.md) proposes a separate test of the
full writable root, authorized bind writes and tmpfs lifetimes.
