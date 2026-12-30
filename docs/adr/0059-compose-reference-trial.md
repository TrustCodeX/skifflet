# ADR 0059 · Qualify one portable Compose project against Docker on Linux

**Status** Proposed · **Date** 2026-12-30

## Context

The [v0.20 shop](../../validation/v0200/README.md) proved an update under
one controller. Its fixed bridge addresses, injected health executable
and external secret grants do not describe a portable local application.
Use the [four-service comparison](0038-docker-conformance.md#four-service-comparison)
to measure a shared subset. Report the original fixture limitations.

## Decision under review

Use one project on two separate Linux amd64 guests. Run each native CLI
against its own local engine. Record the source revision, client and
engine versions, reference API, guest profile, input hashes and sanitized
observations. Pin the platform manifests and preload the same blobs.
Verify the resolved identity before launch. Use the same YAML bytes for
each revision, including network membership, limits and publication.
Reject per-engine overlays and runtime downloads.

Build a portable variant of the Rust invoice API, Nginx, Redis and
PostgreSQL project. Resolve service names on internal networks. Include
probes in the images. Declare explicit non-root identities. Avoid
assuming a particular subnet or host resolver. Reserve a single
loopback HTTP port and a project-owned volume for synthetic invoices.
Keep SQL authentication enabled. Use identical temporary input bytes
for both guests. Keep credential contents, paths from private machines,
raw observations and daemon sockets out of the public report.

For any file secret support, limit the initial profile to a documented
operator-owned location. Reject relative sources in this preview. Future relative paths must
resolve against the project before the same admission checks.
Never accept a client-selected host path in a privileged operation.
Retain the [credential grant](0054-compose-service-policy.md) checks.
Report differences in reference file ownership and delivery separately.

### Evidence

1. Compare the resolved active settings, including commands, users,
   health conditions, memory, CPU, PID limits, volumes and ports.
   Make every normalization explicit. Keep differing fields visible.
2. Delay a provider and observe the dependent before release. Verify
   the HTTP route, private DNS, absence of direct database publication
   and denial of a direct front-to-database path.
3. Create one invoice. Observe a cache miss and hit. Repeat up, change
   only the API, restart the cache, then run ordinary down and fresh up.
   Compare the set of changed containers and the retained SQL total.
   Record any native flags needed for safe revision replacement.
4. Require no leaked listeners or active project after final teardown.
   Keep data removal distinct from ordinary down. Detect missing
   observations, lost writes and extra bindings with negative controls.
   Treat timeouts, partial runs and unsupported options as gaps.

Use the [ADR 0038](0038-docker-conformance.md) verdicts per observation.
A matching response alone cannot establish lifecycle equivalence.
A Docker CLI adapter, benchmark, outbound traffic, fault injection and
reboot qualification are separate trials.

### Proposed isolation

Use the existing Docker-free test guest and a disposable Debian 13
snapshot clone with up to four virtual CPUs and 8 GiB of memory. Keep
management on host loopback. Confine reference installation, daemon
state and Docker networking changes to the clone. Verify package
provenance. Keep workloads offline without shared folders, host sockets
or real credentials. Limit each of four services to one CPU, 256 MiB
and 64 tasks. Preserve earlier state. Only clean identified trial
resources and shut down the clone after inspection.

## Alternatives and consequences

Running both engines on one guest would mix network rules and caches.
Mock configuration comparisons miss lifecycle failures. Separate guests
cost more setup but allow independent observation of the same inputs.

## Outcome

The [Linux v0.21 comparison](../../validation/v0210/README.md) verified
the shop lifecycle and SQL retention twice. Interoperability is partial.
The reference guest had no active loopback mapping and retained extra
anonymous volumes. File secret delivery differed. Keep the guest network
profile explicit and repeat those checks before widening this claim.
