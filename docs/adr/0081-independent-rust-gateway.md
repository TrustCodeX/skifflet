# ADR 0081 · Evaluate an independent Rust gateway alongside the private edge

**Status** Proposed · **Date** 2026-12-31

## Context

[ADR 0080](0080-native-catalog-rollout.md) moved both publishers to the
native engine catalog. The [private edge](0078-private-pulse-failover.md)
still runs a Python experiment. Operators need an independently installable
Rust process whose failure cannot prevent workload supervision. A new
consumer must prove how it handles stale catalog evidence and caller-side
reachability before it can carry the existing route.

## Decision under review

Introduce an optional `skifflet-gateway` binary in the 0.39 development
series. Keep its dependencies and lifecycle separate from the engine.
Use static, operator-owned configuration for the private listener, route,
expected service and interface, image digest and enrolled relay identities.
The pilot covers only the synthetic HTTP contract. Bind exclusively to
IPv4 loopback. No public listener, engine socket, control API, DNS lookup,
arbitrary forwarding, redirect, mutation or automatic configuration reload.

Consume the same bounded host snapshots as the existing receiver over
mutual TLS. Authorize each peer by the configured transport address and
verified TLS identity. A report can qualify a preconfigured route but
cannot choose its destination. Restrict outbound traffic to the enrolled
relays. Keep credentials in the service manager's credential directory
and exclude them from diagnostics and evidence.

Separate catalog polling and HTTP probes from forwarding. Start empty.
Check scope, host, digest, binding, workload identity, observation age,
report ordering and retirement. Duplicate reports must not extend a
lease. Keep an independent monotonic expiry bound. Require fresh catalog
evidence and two consecutive successful identity-checked HTTP probes.
Withdraw on failure, expiry or replacement. Never reuse the previous
instance's successes. Balance eligible replicas in turn. Retry a failed
synthetic read at most once on a different eligible route. Return 503
when no eligible route remains. Bound time, concurrency and message sizes.
Expose local status, inventory and low-cardinality Prometheus metrics.

## Alternatives and consequences

Keeping the existing edge avoids a second transport implementation.
Embedding forwarding into the controller would tie traffic handling to
local workload privileges, restarts and state. A separate gateway keeps
the controller independent at the cost of another process and its own
ephemeral admission history. A single gateway remains a point of failure.

## Validation and rejection criteria

Use isolated peers to exercise mutual authentication, malformed or
conflicting reports, stale evidence, health failure, recovery, replacement,
bounded retry and total outage. Check the route, metrics and identity of
the actual responder. Record divergences from the existing edge.

For a separately authorized parallel trial, run an unprivileged temporary
service with at most half a CPU and 128 MiB of memory for at most five
minutes. Use a separate loopback port and the existing client identity
through the service manager. Send only synthetic GETs to the two authorized
relays. Compare eligible sets and observed identities after both consumers
have qualified their peers. Do not interrupt the reference edge, publishers
or workloads. Keep raw observations private and identify the extra traffic
in the measurement window.

Reject any route outside scope, admission without sufficient evidence,
unbounded retry or unintended exposure. Stop the temporary service and
verify removal of its listener. Replacing the serving edge requires a
separate decision. No release or migration is part of this evaluation.

## Outcome

Pending review.
