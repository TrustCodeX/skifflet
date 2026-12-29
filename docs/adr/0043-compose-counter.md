# ADR 0043 · Reconcile a two-service counter from a Compose file

**Status** Proposed · **Date** 2026-12-29

## Context

[ADR 0025](0025-compose-compatibility.md) separates configuration,
project behavior and Docker client compatibility. The Linux preview can
already [preserve local data](0041-linux-storage-preview.md) and
[connect isolated Alpine jobs](0042-isolated-network-preview.md). A
successful one-off client tells us little about the lifetime of a
multi-service application.

Use the first four operations from [the project lifecycle proposal](0029-compose-project-lifecycle.md)
to test a concrete claim. A second unchanged start should preserve running
service identities. A teardown followed by a new start should replace the
services while retaining the same synthetic records.

## Decision under review

Use one disposable Linux amd64 guest and a fresh deployment. Restrict
execution to a reviewed project named `counter`. Use the pinned Alpine
image offline with fixed Rust application binaries in read-only bundles.
The database service owns a private local volume and accepts only the
counter protocol. The HTTP service reaches the database over a temporary
isolated bridge. Only the web endpoint may be published, on guest IPv4
loopback at TCP 18080. Keep the database off the guest network.

Both jobs run as UID/GID 65532 with no capabilities, no new privileges,
64 MiB and 32 tasks each. Keep the limit of two concurrent jobs. Exclude
external routes, arbitrary commands, host shares, credentials, real data,
firewall changes, guest reboot and package publication. Retain independent
OCI startup deadlines and the existing stop guard.

### Admit the whole project

- Use the existing local Compose normalizer. Compare the effective project,
  including its name, image pins, commands, dependency condition, published
  address and volume mapping, with the reviewed profile. Reject mismatches
  before mutation. The controller independently validates its input through
  the private API. It never opens an operator-supplied YAML path.
- Require a cached verified image. Bind the effective revision to the
  application and runtime policy. A matching resource name alone cannot
  authorize adoption or removal of a volume, process or listener.
- Keep a durable record of the project generation, action identities,
  volume identity and service invocations. Serialize mutations. Preserve
  evidence of partial progress. Refuse ambiguous ownership and expose
  incomplete teardown instead of reporting success.

### Operate the counter

| Command | Bounded behavior |
| --- | --- |
| `up` | Start the database before web under required `service_started`. Return control after startup. Reuse the current pair on an unchanged request. |
| `ps` | Show only the requested project's service identities, observed phases and publication. Distinguish binding from application readiness. |
| `logs` | Return a bounded snapshot of journal output attributed to the selected invocations and services. |
| `down` | Withdraw publication, stop web before the database and collect owned runtime state. Preserve the named volume. Repeating a completed teardown is safe. |

The application must support an HTTP read and an explicit increment.
Acknowledge a mutation only after durable storage. Use an independent
guest client to read the value back. Verify that the web service can
actually reach the database. Treat the ordering condition as a startup
rule, separate from the application's data dependency.

## Alternatives and consequences

A client-side sequence of native run commands can leave an unowned
partial deployment when the terminal closes. Controller-owned state
allows the next request to identify the same generation and reconcile it.
A general Compose scheduler adds decisions about scaling, updates and
restarts before we have tested basic ownership. A fixed profile leaves
these decisions open.

## Validation and rejection criteria

Check a port collision, unsupported input and foreign resource ownership.
Repeat an unchanged start and compare service IDs. Inspect status and
service-specific logs. Exercise real HTTP reads and increments. Tear down
twice, verify withdrawal, start again and read the old value from a fresh
pair. Interrupt the controller, verify fail-closed publication and recover
without duplicate writers. Audit the ledger, data identity, cache,
processes, namespaces, sockets, timers, cgroups and guest network state.
Reject unintended exposure, data loss or cross-project cleanup.

## Outcome

Open for review. This trial does not establish general Compose support,
health-check parity, Docker API compatibility, arbitrary image execution,
automatic restart policies, scaling, live log streaming or `down -v`.
The wider acceptance project in ADR 0025 remains a separate comparison.
