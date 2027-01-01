# ADR 0093 · Delegate only a closed Compose profile to a node agent

**Status** Proposed · **Date** 2027-01-01

## Context

The Cloud agent translates assignments into local requests. Its
`agent/engine-interface.md` at Cloud commit
`cc7abaee04bc7ed2db0f8e1831192c0e1d2f86bf` is the contract.
Cloud ADR 0008 reserves delegation to the operator. The existing
[hosted profile](0083-hosted-site-boundary.md) grants one exact
model and assumes a dedicated guest. Repository authority introduces
a different trust boundary. Keep the current operator interface and
hosted profile unchanged.

## Decision under review

Use a separate opt-in controller profile in a dedicated guest for
one trust domain. The root operator installs a versioned JSON file
outside agent-writable directories. Reject missing, malformed, linked,
unexpectedly owned or writable inputs. Never accept a path, credentials
or policy changes over the wire. Keep the controller and operator
socket root-only. Provide a distinct Unix listener with kernel peer UID
checks before protocol negotiation. No TCP listener or forwarding of
raw requests to the operator socket.

Bind a stable operator-assigned scope to its own persistent state,
including images, operations, receipts, project names and catalog.
A name prefix alone cannot prove ownership. Exclude operator projects
even when their names match. Authorize only the exact agent model
and digest-qualified repositories. Apply local resource and isolation
checks before any worker action. The image worker stays unprivileged.
Credentials are scoped to the configured registry and unavailable to
workloads or the agent. Never follow an untrusted credential redirect.

Keep the versioned policy fingerprint separate from the project revision.
Check it at admission and again before effect. Record scope, request key,
intent and canonical payload durably before the effect. Replay identical
requests and reject key reuse with changed inputs. An uncertain operation
must remain visible and held across restart. Return complete scoped
catalogs or fail the query. Count overlapping revisions and pending
admissions against capacity. Pin referenced images through rollback,
recovery and in-flight operations.

## Contract decisions requested

1. Reconcile the dedicated-site boundary with overlapping deployments.
   Permit only versions in the same trusted placement. No cross-customer
   service sharing. A delegation cannot infer tenancy from a project hash.
2. Require an unprivileged target port, explicitly bounded environment
   and resource ranges. Reject incompatible assignments before claiming
   work. The current Cloud validator accepts inputs outside these limits.
3. Define a drain-only capability and a UID rotation procedure. The
   current agent advertises start and stop together. Do not let a new
   UID inherit old projects or allow a revoked principal to launch work.
   Distinguish emergency removal of all access from planned drainage.
4. Specify registry authentication, CA trust and token endpoints in a
   separate operator-managed configuration. Identify a test registry
   and two approved platform digests before testing a real rollout.

## Alternatives and consequences

A privileged helper rewriting grants would expose administrative power.
A second listener sharing unscoped state could disclose or destroy
operator workloads. Separate state costs disk space and needs explicit
reconciliation of ports and aggregate resource claims. Refuse activation
when dependencies or ownership evidence are unavailable.

## Validation and rejection criteria

Do not advertise `compose-delegation:1` until contract items 1–10 pass
against the real engine and agent. Require both positive and negative
peer tests, denied model mutations, full scoped snapshots, verified
registry pulls, capacity and reclamation, rollback, lost responses,
process kills before and after durable boundaries, and a real guest
reboot with the agent absent. Test hot revocation and port retention
separately before general use. Keep the [hosted qualification
gates](../qualification/hosted-sites.md) open. Roll back by draining,
withdrawing the dedicated listener and preserving evidence for review.
