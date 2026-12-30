# ADR 0062 · Delegate individual container lifecycle operations

**Status** Proposed · **Date** 2026-12-30

## Context

[ADR 0061](0061-observe-docker-project.md) grants one local principal a
read-only view of a project. Docker clients also address individual
containers to start, stop, restart and remove them. A project-wide stop
would interrupt siblings. Reusing the observation grant would give every
reader control. [ADR 0030](0030-docker-engine-api.md) requires verified
delegation, durable receipts and explicit handling of uncertain outcomes.

## Decision under review

Keep the existing reader read-only. Require a separate opt-in local
control context with its own Unix socket and dedicated principal. Check
kernel peer credentials at both boundaries. The controller selects the
project and verifies the operation against the current member, its
container identity and invocation. Do not trust a role, project, command,
PID, policy or filesystem path supplied over HTTP. The adapter has no
access to the operator socket, SQLite, systemd or the journal.

Admit only the following operations for independently managed services
in the approved offline project. Resolve exact names, full IDs and unique
prefixes. Fence delayed work against replacement. Keep the controller
as the sole writer and use its existing admission and supervision paths.

| Docker command | Required outcome |
| --- | --- |
| start | Resume a stopped member with its retained ID, creation time and named volume. An already running member must not launch a second process. |
| stop | Stop the selected invocation, collect its exit and retain a reusable container. A repeated stop must not affect another invocation. |
| restart | Start a new invocation of the same container. Preserve sibling identity and process continuity. |
| rm | Remove only a confirmed stopped container. Reject removal while running. Preserve named volumes and invalidate the old ID. |

Decline force removal, volume removal, attach, custom signals, unsupported
timeouts, creation and arbitrary request bodies. Do not expose this grant
over TCP or change the default Docker context. Do not forward requests to
another daemon. Keep a durable receipt for accepted changes. A lost reply
must not trigger an implicit retry. Treat another uncorrelated restart as
a new request. Keep transient, conflicting and failed states distinguishable
from successful completion.

## Alternatives and consequences

Granting the native operator socket to the HTTP adapter would delegate
unrelated commands. Treating a container as an entire Compose project
would break isolation between services. Explicit per-member intent adds
states that native reconciliation must respect. Removing a member changes
the actual membership without editing the declared project. Document how
the operator can reconcile that difference.

## Validation and rejection criteria

Exercise the original Linux amd64 Docker CLI 29.9.3 without a Docker
daemon. Use separate disposable state with at most two unprivileged
local Redis services pinned by digest, each limited to one CPU, 64 MiB
and 32 tasks. Use synthetic data, a named volume and an internal network
without egress or published ports. No real credentials, host shares,
firewall changes, reboot or release.

Compare Docker observations with native state after each operation.
Check stale targets, reader denials, unsupported options, retries,
sibling continuity and volume identity. Reject any successful response
without the requested effect, unrequested restart, new write access for
readers or deletion of another resource. Retire the synthetic volume by
verified identity only after the retention check.

## Outcome

The [Linux v0.24 report](../../validation/v0240/README.md) records the
original-client trial, operation limits and cleanup. This decision does not
qualify a general Docker API endpoint or the original Compose plugin.
