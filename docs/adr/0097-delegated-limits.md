# ADR 0097 · Report effective delegated limits

**Status** Proposed · **Date** 2027-01-01

## Context

The control plane needs admission bounds before submitting a deployment.
The agent already understands an optional limits object on info.

## Decision under review

After ADR 0096, add limits to delegated info under compose-delegation:1.
Return inclusive cpu_millis and memory_mib pairs, min_container_port,
max_env, max_env_entry_bytes, max_env_total_bytes and max_workloads.
Intersect the compiled bounds with the validated policy. Continue refusing
an invalid policy at startup. Count UTF-8 bytes of NAME=value and the
compact JSON array of those strings. Do not expose secrets or free slots.
The engine must recheck every up. Return denied for disallowed input
and conflict with capacity_exhausted for temporary saturation.

## Validation and consequences

Exercise minimum, example and maximum policies and boundary refusals.
Preserve operator info and support clients ignoring the extension.
Keep the ADR 0048 ceilings until a separate review covers aggregate node
budgets, cgroup readback, pressure, OOM, concurrent recovery and rollback.
Revisit protocol versioning if clients require closed response shapes.
