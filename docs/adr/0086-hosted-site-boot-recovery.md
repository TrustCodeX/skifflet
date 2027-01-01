# ADR 0086 · Resume a verified immutable site once after boot loss

**Status** Proposed · **Date** 2027-01-01

## Context

In the [paired power trial](../../validation/hosted-site/power/REPORT.md)
both controllers reopened their original ledgers. Neither service answered
afterward. [ADR 0058](0058-project-reconciliation.md) holds uncertain
ownership for review. A separate decision is needed to allow a fresh
invocation after losing a running site.

## Decision under review

Keep manual review as the default. Allow a new installation of the closed
[hosted site profile](0083-hosted-site-boundary.md) to opt in through its
operator-controlled systemd unit. Bind the installation to its guest UUID,
state filesystem UUID, state directory, engine identity, binary and helper
digests, and the exact policy. Verify the actual guest and backing device
on boot. Reject missing or changed bindings. Do not enroll existing state
by toggling an environment variable. No public API can enable recovery.

After an observed boot change, first durably withdraw any claim to the
old running state. Only consider a single previously running, immutable
site with a successful deployment receipt and one unambiguous original
owner. Require matching boot, generation, project, model, image, command,
user, resource settings, policy and launch evidence. Reject incomplete
operations, manual stops, termination evidence, lost routes, conflicting
reservations and failed validation. A controller restart on the same
boot cannot consume another attempt.

Allow one replacement per deployment generation. Preserve the old
invocation as interrupted with unknown exit status. Never reuse its
process evidence. Rebuild the launch intent from the current grant and
verified local image. Reserve a fresh private network and loopback port
before switching ownership. Record retirement and the new attempt in a
single transaction before any manager submission. Retain the project
generation and revision. A second boot loss with the replacement owner
requires operator review. A failed or interrupted admission grants no
additional retries. Keep normal startup deadlines and require fresh
process, route and independent HTTP evidence before declaring success.

## Alternatives and validation

Blindly replaying Compose up can override a manual stop or duplicate an
owner. A fresh ledger hides discontinuity. Keep both out of the recovery
path. No storage mounts, credentials, external connections or broader
service classes are added.

Repeat [ADR 0085](0085-guest-storage-and-power-loss.md) in fresh directories
on the two disposable guests. Retain the original per-guest and parent
limits, one cut at a time, receipt checks, negative controls, independent
observer and shutdown checks. After each cold return require the same
deployment, a distinct verified live invocation, correct static content,
41 successful probes over 40 seconds after bounded startup and 181 correct
neighbor responses. Measure the delay to the first correct response
separately. An unsatisfied check blocks the corresponding gate.

This is one laboratory recovery policy for a trusted operator and an
immutable serving image. It does not authenticate placement or qualify
a physical power cut, product storage, failover or paid use.
