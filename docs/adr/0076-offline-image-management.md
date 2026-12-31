# ADR 0076 · Manage the local image inventory through the Docker API

**Status** Proposed · **Date** 2026-12-31

## Context

[ADR 0075](0075-trusted-repository-tags.md) separates immutable platform
manifests from mutable tags. Operators need to see those identities,
add local aliases and reclaim unused content without changing containers.

## Decision under review

Use the original Docker CLI over a private context. Keep filesystem and
ledger access in the single engine writer. Route list, inspect, tag,
remove and prune through typed requests from the unprivileged adapter.
Keep list and inspection read-only and avoid exposing host paths, image
environment values, credentials or arbitrary annotations.

* Report the config digest as image ID, the selected Linux amd64 manifest
  as repository digest and the active tag set separately. Resolve unique
  ID prefixes, exact repository digests and canonical tags. Reject ambiguity.
* Require independent, explicit operator authority for mutations. Restrict
  aliases to the same repository. Reject tag replacement, reserved names,
  unsupported selectors, force deletion and unsupported filters.
* Untag a single alias without removing other names. Refuse removal of a
  revision referenced by any live, stopped or created container. Reject
  ambiguous deletion by ID with multiple tags. Ordinary prune only retires
  untagged, unreferenced images. Exclude broad all-image pruning.
* Validate content and references before mutation. Publish the tag index
  atomically before retiring an unreferenced directory. On interruption,
  prefer an untagged image to a dangling pointer. Hide retired content
  from readers immediately. Recheck protection on every destructive call.
  Never follow caller-supplied paths or act on another deployment.

Keep the historical immutable inventory limit. No registry deletion,
background cleanup, host Docker socket, build cache or volume operations
are part of this decision.

## Alternatives and consequences

Sharing a writable store with the previous controller would bypass its
ownership and invalidate its in-memory inventory. A separate copy costs
space but allows deterministic recovery and comparison. Config IDs
can map to multiple platform manifests. A client must use an unambiguous
reference when the controller cannot select a single revision.

## Trial boundary

On the existing isolated Debian guest, copy only the three verified
Alpine and BusyBox revisions into a fresh private store. Check the source
before and after the trial. Include a deliberately untagged copy. Use
Docker CLI 29.9.3 to exercise all five commands, refusal cases, retention
and revocation. Admit at most two offline, read-only UID 65532 jobs
bounded by one CPU, 64 MiB and 32 tasks each. No downloads, credentials,
mounts, ports, firewall change, reboot, release or merge. Revoke trial
grants and leave earlier installations unchanged.

## Evidence

The [Docker CLI trial](../../validation/v0380/README.md) records reference
protection, alias persistence and pruning in the [offline profile](../../packaging/v0380/README.md).
