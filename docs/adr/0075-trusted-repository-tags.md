# ADR 0075 · Resolve mutable Docker Hub tags by repository trust

**Status** Proposed · **Date** 2026-12-31

## Context

[ADR 0074](0074-automatic-pull-on-miss.md) deliberately rejects a moved
tag. Operators also need a way to delegate release selection to specific
publishers without granting that power to every repository a user can run.

## Decision under review

Add a separate, locked by default deployment. Policy version 5 lists exact
canonical Docker Hub repositories under `trusted_repositories`. The list
is intersected with the host importer policy. No wildcard, registry
override or client credential can extend it. Trust authorizes acquisition
of tags only. Keep version 4 pinning and its correlated miss protocol
available for installations requiring preapproval of every digest.

An authorized create miss lets the original client request a pull.
A cache hit stays local by default. Both direct pull and `--pull=always`
use the same refresh endpoint, so either requires independent download
authority, even for cached tags. Never start an object on a failed pull.
Execution still requires a matching rule, command and resource limits at
create and start. A digest-specific execution grant cannot preauthorize
a cold run of an unknown revision. An operator may import first.

Check current grants at submission, polling and publication. Resolve
Linux amd64, verify the manifest, config, layers and extracted tree,
then publish immutable content before atomically switching a private,
durable tag index. Keep prior revisions usable by existing objects by
digest, including across controller restarts. Reject cross-repository
aliasing. Preserve the previous binding on validation or admission failure.
Bound retained content and refuse further growth when full. Exclude
background refresh, automatic replacement of running jobs and pruning.

## Consequences

A compromised trusted publisher can change future code. Digest checks
verify integrity, not publisher intent. Use pins for reproducibility.
Explicit pull consumes bandwidth even if a tag has not moved. Unreferenced
verified revisions can consume slots after interruption.

## Trial boundary

Use the original Docker CLI with official Alpine and BusyBox tags and
independent digest observations. Simulate drift with already verified
revisions from one repository. Verify failed refresh, offline reuse,
denied permissions, revocation and cleanup. Limit importer HTTPS to
Docker Hub destinations for at most 120 seconds with expiry and verified
restoration, without guest DNS. Allow at most two offline UID 65532 jobs
with read-only roots, one CPU, 64 MiB and 32 tasks each. No credentials,
volumes, ports, reboot, release or merge. Preserve existing deployments.

## Evidence

The [Docker CLI trial](../../validation/v0370/README.md) documents the
simulated old binding, live refresh and controller restart. The
[operator guide](../../packaging/v0370/README.md) describes version 5.
