# ADR 0050 · Run Compose services from verified OCI images

**Status** Proposed · **Date** 2026-12-29

## Context

The [counter](0043-compose-counter.md) and [server](0044-compose-services.md)
projects test fixed roles, commands and service names. The public image
deployment rejects Compose even though [application networking](0049-application-network.md)
already supports isolated peers and a guest TCP listener. A YAML file
should be able to select admitted applications without teaching the
engine their names, arguments or application protocols.

## Decision under review

Implement a Linux subset of the [project lifecycle](0029-compose-project-lifecycle.md).
Keep the historical profiles available separately. Require an explicit
operator grant for OCI Compose and use the same image, command, environment,
resource and network checks as native launches. The controller owns all
mutations. The CLI parses a bounded local file and submits normalized data.
It never starts containers itself.

### Validate a complete project before launch

- Support one active project with one or two services. Keep the project
  name, service key, immutable platform digest and invocation ID distinct.
  Retain one concurrent job per digest. Accept different project and
  service names without a new binary.
- Use local verified public images pinned by digest, explicit read-only
  roots and `pull_policy: never`. Pull separately before entering the
  offline phase. Preserve image entrypoints and literal command lists.
  Apply the [launch policy](0048-application-profiles.md) to each service.
  Keep inputs synthetic and exclude secrets.
- Validate the graph, policy, image availability, arguments, resources,
  network and mapping again on the server. Reject unsupported fields,
  unknown references, cycles and collisions before launching any service.
  Direct API callers must meet the same requirements as CLI callers.
- Use the implicit project network or one declared private bridge shared
  by the services. Resolve service keys as local DNS labels. Scope
  registrations to the active network generation. Keep the catalog out
  of DNS and forwarding. Only an explicit port declaration may request
  the guest loopback listener. Reserve the real socket before admitting
  the project, including when the publisher starts second.

### Reconcile by generation

Bind request keys to the project, action and normalized revision. Persist
the plan, operation receipt and owned invocation identities before
executing work. Reuse a matching running project on repeated `up`.
Reject changed inputs under the same key. Require explicit teardown
before changing a live revision. Block conflicting direct mutations
while the project owns the services.

Start providers before dependents. Support required `service_started`
dependencies and their short form. A running process satisfies startup
order. DNS registration, port binding and application readiness remain
separate observations. Expose service status and actual bindings through
`ps` and scope `logs` to the recorded invocations.

Stop dependents before providers during `down`. Release reservations
and collect only workloads owned by the recorded project generation.
Repeat teardown safely. On startup failure or controller loss, fail
closed, reconcile partial work and require fresh authorization to start
a replacement. Never resurrect a binding by replaying an old receipt.

## Alternatives and consequences

Adding another fixed project would verify one file and leave the image
path unchanged. A CLI loop over individual runs would lose ownership on
disconnect and could discover a port collision after starting a provider.
Controller planning adds persistent state and requires recovery checks.
This profile leaves builds, implicit pulls, volumes, arbitrary health
commands, automatic restart, scaling, multiple networks, external access
and Docker API compatibility for separate reviews. Keep unsupported
requests explicit under [ADR 0025](0025-compose-compatibility.md).

## Validation and rejection criteria

Use a fresh Linux amd64 deployment on a disposable guest. Reuse the two
reviewed Node.js and Python Alpine platform digests. Limit the unprivileged
importer to a 2 GiB service budget and timed registry HTTPS destinations
for at most 120 seconds. Verify the original firewall before applications
start. Keep at most two services at UID 65532 with read-only roots,
no effective capabilities, no new privileges, seccomp and at most one
CPU, 256 MiB and 64 tasks each. No host shares, credentials, external
DNS, egress or guest exposure beyond TCP 127.0.0.1:18080.

Run a Node.js HTTP API and a Python service using in-memory SQLite with
synthetic data. Check service-name lookup, an actual HTTP response,
startup order, repeated `up`, identity reuse, scoped `ps` and `logs`,
port collision, controller interruption and repeated `down`. Vary names
or publication in a second model to rule out fixed application roles.
Reject partial admission, stale bindings, cross-project operations,
orphaned helpers, leaked workloads or any guest network drift.

[ADR 0051](0051-stateful-compose.md) proposes persistent data, disposable writes, health checks and bounded retries.

## Outcome

Open for review. The proposed experiment includes no guest reboot, package
publication, release or merge.

The [v0.12 report](../../validation/v0120/RESULTS.md) observed two
projects in sequence, including refusal of concurrent ownership.
[ADR 0055](0055-concurrent-compose-projects.md) proposes concurrent
projects. [ADR 0056](0056-project-network-policy.md) separately reviews
more than one network and host publication.
