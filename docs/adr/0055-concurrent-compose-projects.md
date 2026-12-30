# ADR 0055 · Run independent Compose projects under one controller

**Status** Proposed · **Date** 2026-12-30

## Context

The [OCI Compose trial](../../validation/v0120/RESULTS.md) deliberately
refused a second active project. The [stateful trial](0051-stateful-compose.md)
ordered one provider and one consumer. A third service may depend on
several providers. A second team may use the same service keys, aliases
and image digests without sharing a deployment or its data.

## Decision under review

Keep a single Linux controller and ledger writer. Replace the global
active-project restriction with scoped project records, explicit host
budgets and durable per-resource reservations. Use the
[project identity rules](0029-compose-project-lifecycle.md#map-project-and-runtime-identity)
and [service policy](0054-compose-service-policy.md). Start with one
replica per service. Leave scaling, external networks, cross-host
scheduling and implicit sharing outside this step.

### Preserve identity through concurrent operations

- Resolve the effective project name within a trusted operator scope
  and engine context. Assign a stable project ID. Persist service keys,
  workload slots, container generations and invocation identities
  separately. An identical digest may back several containers.
- Scope receipts by caller, project and request key. Store the normalized
  request digest and expected revision. A conflicting reuse fails. A
  replay returns the recorded result even after another generation starts.
- Serialize changes to one project. Acquire conflicting resources in a
  stable order. Enforce per-project and host limits on services, pending
  actions, CPU, memory, tasks, storage and endpoints. Account for reserved
  and running work. Bound the model size and graph depth at both ends of
  the API. Refuse overflow before creating resources.
- Record the owner and generation before each external effect. Release
  the database transaction while waiting. Recheck ownership before
  committing the observation. A blocked health gate must leave another
  project's reads, starts and stops available.
- Filter inventory, logs, events and teardown by authorized project ID.
  Never discover ownership from a generated name prefix. Refuse direct
  mutations that would circumvent project ownership.

For example, `east/db` and `west/db` can use one immutable image
while holding independent volume IDs and DNS bindings. If both request
one host socket, exactly one reservation succeeds. The losing project
retains its previous resources and reports the conflicting endpoint
without exposing another caller's project details.

### Evaluate the whole dependency graph

Validate every active edge and detect missing providers and cycles before
launch. Give independent ready services a deterministic scheduling order
within the available budget. Evaluate each incoming edge against the
provider's current invocation. Require confirmed start, current positive
health or a recorded successful job exit for the respective condition.
Reject unsupported optional edges and restart propagation explicitly.

Hold consumers until every required edge passes. Recheck before release
when a provider changes. A timeout identifies the blocking edges and
leaves unrelated projects running. Stop dependents before providers.
Do not turn a later negative probe into an implicit cascade.

Expose stable service and instance IDs to the
[catalog reader](0023-versioned-catalog-reports.md).
Label ordering edges as declarations. Preserve the distinction between
start order and [caller reachability](0009-consumer-reachability-and-impact.md).
A missing catalog cannot stall a local operation.

## Alternatives and consequences

A controller per project isolates queues but needs a second authority
for ports and host quotas. A global operation lock makes a slow provider
block unrelated tenants. Scoped reservations require crash reconciliation
and explicit fairness. On uncertainty freeze the affected reservation
and expose its owner to authorized inspection.

## Validation and rejection criteria

Run two isolated projects with overlapping service keys and one shared
image digest. Give one a provider that is slow to become healthy and a
consumer with two prerequisites. Start, inspect and stop the other during
the wait. Exercise a failed one-off prerequisite, a cycle, simultaneous
updates, host capacity exhaustion and a port collision. Repeat an old
teardown after recreation. Reject any early consumer, duplicate invocation,
cross-project visibility, lost reservation or cleanup of another owner.
Repeat with a controller interruption between reservation and launch.

## Outcome

The [Linux v0.17 preview](../../validation/v0170/README.md) exercises
a bounded subset of this proposal. The decision remains under review.

The guest ran two independent projects, with up to six reserved
services. The implementation exposes local service identities. Multi-tenant
authorization and a distributed catalog feed remain outside this profile.
