# ADR 0014 · Separate local execution, observation and control

**Status** Proposed · **Date** 2026-12-27

## Context

The [live catalog](0008-live-service-catalog.md) should explain the effect
of losing a replica even when its host stops reporting. A host may still be
serving traffic while an operator sees an expired lease. Acting on that lease
could replace a healthy process or remove the last path for a caller.
The engine also needs to work on one disconnected host.

## Decision under review

### Define authority and the direction of data flow

| Responsibility | Authority | Inputs and outputs |
| --- | --- | --- |
| Control | The authorized local operator requests a change. The controller validates and serializes it. | Reviewed declaration and explicit request to [durable local intent](0013-local-state-and-reconciliation.md). |
| Execution | The launcher creates the workload. PID 1 supervises it. Local helpers preserve results. | Validated invocation to process, logs and local evidence under [ADR 0011](0011-process-ownership-and-lifecycle.md). |
| Observation | A host reporter exports a read-only view of reconciled state. Telemetry sources contribute independent call evidence. | Versioned snapshots and changes to a catalog that can explain [caller impact](0009-consumer-reachability-and-impact.md). |

The controller reconciles execution evidence locally. A request for a change
must pass the same local authorization, isolation, identity and idempotency
checks regardless of its origin. A reporter has no command channel to the
launcher. The runtime receives no catalog credentials. Keep DNS, existing
routing and application fallback independent of observation.

For example, a projected drain can show that checkout on D would lose
`payments.charge`. Neither the projection nor a later expired lease may
drain the host, reroute calls, authorize access or restart a replica.

The [native Compose planner](0029-compose-project-lifecycle.md) and the
[optional Engine API adapter](0030-docker-engine-api.md) are control
clients. Neither can use the reporter as a command channel. Network
discovery and forwarding must continue if the catalog disconnects.
Enabling a local compatibility socket grants no remote management mode.

### Preserve the same host behavior in each mode

- **Standalone** — Default. Store the Service contract, invocation and
  Instance locally. Require no network listener, exporter, collector or
  remote credentials. The proposed [local control socket](0022-local-api-and-cli.md)
  is private to the guest operator.
- **Connected** — Opt in to reporting after separate review. Use a bounded,
  asynchronous reader of committed observations. Keep the reader in a
  separate process for the first [integrated engine](0020-integrated-rust-engine.md).
- **Managed** — Reserve for a separate decision. A future control endpoint
  needs an authority model, authentication, conflict handling, audit and
  disconnected behavior. Enabling observation grants no such access.

### Bound failures and recovery

| Unavailable component | Local consequence | What an observer may infer |
| --- | --- | --- |
| CLI or controller | Existing units, output and result capture continue. Reconcile before retrying an uncertain request. | Coverage may expire. Process state then becomes unknown remotely. |
| Local database or evidence storage | Block new starts. Preserve independently writable evidence and reconcile after recovery. | Mark gaps. Missing evidence cannot prove success. |
| Manager or journal | Stop admission on lost prerequisites. Investigate supervision and stream continuity separately. | Record the affected interval. A host reboot invalidates old process identity. |
| Reporter, network or catalog | Continue local start, stop, recovery and cleanup. Bound queue memory, CPU and retry rate. | Expire leases independently. Require a fresh snapshot after a gap. |
| Call telemetry | Keep contracts, local execution and host reports intact. | Mark missing path coverage. A silent caller may still depend on the provider. |

Never block local actions, exit capture or application requests on export.
On overflow discard pending deltas, mark the gap and resynchronize using
[reporter generations and sequence numbers](0008-live-service-catalog.md#reconcile-host-reports).
Bound reader lifetimes so a slow export cannot retain a database lock.
Authenticate host reports, scope access by trust domain and environment,
and export only [approved metadata](0006-isolation.md#protect-service-identity-and-observations).
Keep raw logs, secrets and request contents local.

## Alternatives and consequences

A mandatory central coordinator could order changes across hosts but adds
an availability dependency. Independent local control accepts stale remote
views and requires explicit reconciliation. Disable reporting and withdraw
derived assessments if isolation fails. Preserve the underlying local history.

## Validation and rejection criteria

Compare the same lifecycle trace with reporting disabled, healthy, stalled
and disconnected. Saturate the queue and replay stale removals after address
reuse. Verify bounded cost, identical local outcomes, explicit loss of
coverage and recovery from a fresh snapshot. Repeat the
[drain example](0009-consumer-reachability-and-impact.md#worked-example)
without changing any runtime or route. Reject any dependency on a remote
acknowledgement, unauthorized write, unbounded backlog or false certainty.

## Outcome

Open for review. [Stage 6](../../experiments/stage6/results/README.md)
preserved the same lifecycle outcomes across four reader conditions,
including an undrained pipe. The [stage 7 replay](../../experiments/stage7/results/README.md)
had no control channel or traffic. The [report contract](0023-versioned-catalog-reports.md)
must preserve this separation during integration. Remote control,
discovery and automatic maintenance remain outside the proposal.
