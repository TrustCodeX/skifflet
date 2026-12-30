# ADR 0034 · Publish a versioned local engine API and share a Rust client

**Status** Proposed · **Date** 2026-12-28

## Context

The [local trial](0022-local-api-and-cli.md) exercises a bounded protocol
with a single root operator. An independently updated CLI, Desktop and
Docker adapter need stable semantics for discovery, authorization and
recovery. Parsing terminal output would couple them to formatting and
lose the distinction between transport failure and an unknown result.

## Decision under review

Publish a local protocol specification, example exchanges and compatibility
fixtures alongside a Rust library named `skifflet-client`. Keep the private
alpha protocol separate. Use a distinct endpoint for the public contract.
Public refers to documentation and client support. Keep access local and
deny it by default.

### Negotiate before acting

1. Verify the selected local endpoint and peer. Use a protected Unix socket
   on Linux. The [Mac manager](0035-persistent-macos-vm.md) must establish
   an authenticated, scoped guest session before forwarding typed requests.
2. Exchange bounded, length-prefixed JSON discovery frames. Select the
   highest common major and minor pair. Return the engine identity, boot
   epoch, supported operations, effective scope and size limits. Refuse
   incompatible peers before any mutation. Reconnect and renegotiate after
   an identity or epoch change. Require explicit selection of a new engine.
3. Freeze required fields and meanings within a major version. Gate new
   optional features by minor version and capability. Reject duplicate,
   unknown or oversized request fields. Permit additive optional response
   metadata. Treat an unknown result state as unresolved and retain its
   diagnostic code. Never infer a feature from the package version.

### Preserve authority and results

The engine authenticates each caller and rechecks scope per operation.
Separate inventory, logs, lifecycle, settings and interactive execution.
A reader receives only authorized projections. A proxy must prove delegated
identity and scope to the engine. Deny unverified delegation. Never trust
a caller ID in a request body.

Expose typed discovery, inventory, inspection, logs, wait and lifecycle
operations. Negotiate catalog queries, settings and project operations
independently. Return a revision with each settings snapshot. Accept only
declared fields and ranges, reject stale revisions atomically and distinguish
effective values from changes awaiting restart. Never accept arbitrary
configuration files or service commands. Bind process actions
to an invocation and project actions to the observed generation.
Return a receipt for acceptance, then query the outcome independently.
Keep errors such as denied, unsupported, conflict, expired wait and
unavailable transport distinct from a recorded workload exit.

The SDK preserves the caller's original request key and parameters across
an explicit retry under [ADR 0022](0022-local-api-and-cli.md). Never
retry a mutation with a new key after a disconnect. Bound pages, streams
and deadlines. Mark gaps, discard stale cursors and refresh a snapshot
after a restart. Cancelling a read releases only that subscription.

### Negotiate project capabilities independently

Expose limits on the normalized model and distinguish support for
[service fields](0054-compose-service-policy.md) from an authorization
to use them. Report the current policy revision without disclosing
credential contents. For [project updates](0058-project-reconciliation.md),
return per-action progress under the original receipt so a reconnecting
client can distinguish a blocked service from a completed operation.

## Alternatives and consequences

A private shared crate is cheaper to maintain but makes client upgrades
depend on engine internals. A documented wire contract costs compatibility
tests for every supported pair. Keep the last compatible client available
when negotiation fails. Never fall back to a privileged internal endpoint.

## Validation and rejection criteria

Exercise old and new SDKs plus an independent decoder against the same
fixtures. Compare CLI and Desktop results for a lost start reply, exit 42,
a stale settings revision and a denied stop. Restart the controller with
a slow reader attached. Reject a duplicate start, an unmarked gap, any
cross-scope disclosure or a mutation after failed negotiation.

## Outcome

Open for review. No stable wire version, public socket or SDK is available
from the [alpha package](0031-linux-alpha-package.md).
