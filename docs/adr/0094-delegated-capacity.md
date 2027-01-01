# ADR 0094 · Bound delegated workload and image capacity

**Status** Proposed · **Date** 2027-01-01

## Context

[ADR 0093](0093-agent-delegation.md) restricts the delegated controller
to one trust domain and a fresh, private store. Cloud contract item 9
requires capacity from the operator delegation and removal of unused
images. A fixed array of eight lifetime registrations cannot recycle
a slot after deleting the corresponding directory. Counting only running
services also misses overlapping revisions, starts and recovery holds.

## Decision under review

Use max_workloads as the concurrent project budget in the lab profile.
Charge each non-down generation until teardown completes. Each project
has exactly one service. Keep the operator profiles unchanged. Use one
controller to serialize admission, publication and collection. Reject an
unsupported budget at startup instead of silently lowering it.

For a budget N, allow 2N + 1 resident manifests. Count a shared digest
once. Protect the last N down generations by admission order across the
scope as a rollback window, in addition to all active references. This
is a scope-wide window because the wire model has no stable service ID
across allocations. Also protect the most recent successful pull while
the agent prepares its start. No upload or retention override is exposed.
Before a new digest pull at capacity, reclaim one eligible entry. Recheck
ownership and references before retirement. Protect unresolved or unclean
attempts, all live projects including failed or recovering generations,
pending changes and a recent rollback window. Never collect during an
active pull. Refuse admission when no candidate is safe. No agent-supplied
path, delete operation or access to the operator store.

## Alternatives and consequences

Unbounded registration accumulates memory and eventually fills disk.
A timer introduces races with publication. Pressure-based retirement
keeps idle images available until space is needed. This bounds entries,
not bytes. Keep the existing disk reserve and worker budgets. Historical
receipts must remain readable after collection. An older rollback may
require another verified download. Never infer an arbitrary Cloud
rollback target from a project hash.

## Validation and rejection criteria

Use fresh guest state, the real node agent, local HTTPS and synthetic
digest-pinned sites. Exercise the last workload slot and refusal beyond
the budget. Cycle through more than eight distinct images without a
controller restart. Check the catalog, HTTP responses, disk inventory,
replay and rollback. Reject the change on duplicate effects, removal
of protected content, cross-scope access or a silent capacity override.
In a guest with N = 3, require refusal of a fourth project without
a new attempt, no more than seven resident images, and reuse of the
previous version without another registry fetch. Keep the general capability, shared hosting and production rollout blocked.
