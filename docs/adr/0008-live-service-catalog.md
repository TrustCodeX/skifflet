# ADR 0008 · Build a live service catalog from contracts, instances and observed calls

**Status** Proposed · **Date** 2026-12-27

## Context

A checkout service runs on host A. Its payment provider runs on hosts B and C.
An operator wants to drain B. Which callers depend on payments? Can checkout
still reach a ready replica? Which callers have we seen that nobody declared?
Startup order alone cannot answer those questions.

Skifflet needs consistent identities on the [first host](0002-workload-boundary.md)
so that a future reader can correlate reports from several hosts. The shared
catalog is optional. A disconnected host must still be able to start, supervise,
recover and stop its own workloads.

## Decision under review

### Service model

Use four concepts in local records and in the proposed multi-host view.

| Concept | Identity and lifetime | Example |
| --- | --- | --- |
| Service | A logical provider or consumer keyed by trust domain, environment, namespace and name. It survives moves, upgrades and periods with zero instances. | The production `shop/payments` service |
| Instance | One realization of a Service. Assign a unique ID when a start attempt creates a workload. Keep it through controller recovery and replace it on a new start. | The replicas on B and C have distinct IDs. |
| Interface | A named contract offered by a Service, with an interaction type and protocol. One Interface may have many concrete endpoints. | Payments offers `charge` over HTTPS. |
| Dependency | A directed declaration from a consumer Service and operation to a provider's Interface, with criticality and fallback behavior. | Checkout needs `payments.charge` to place an order. |

An [invocation](0005-recovery.md) identifies a start attempt. A failed attempt
can leave evidence without creating an Instance. A short job can create an
Instance without exposing an Interface. A reporter must never invent a
listening port to make a job visible.

```mermaid
flowchart LR
    C["shop/checkout"] -->|requires for place_order| I["charge · HTTPS"]
    P["shop/payments"] -->|offers| I
    P -->|runs as| B["Instance on B"]
    P -->|runs as| D["Instance on C"]
    B -.->|serves| I
    D -.->|serves| I
```

### Sources of evidence

Expose a versioned, read-only view of three independent sources. Keep their
owners and retention policies separate. An existing catalog may consume this
view. The local model requires no central database or discovery protocol.

| Question | Owner | Facts | Lifetime |
| --- | --- | --- | --- |
| What is intended? | Service owner | Provided interfaces, required and optional dependencies, environment, fallback behavior | Until the declaration changes |
| What is present? | Host reporter | Instance, invocation, host, network scope, address, version, readiness and drain state | Renewable lease per instance |
| What communicated? | Telemetry source | Caller and network scope, target, path, protocol, observation window, attempts, outcomes and attribution quality | Bounded window and retained history |

### Identify a service independently of its address

Key an Interface by its Service and interface name. Bind each endpoint to
an Instance, Interface, network scope and validity interval. Keep host, image
revision and address as attributes. Two networks may reuse an IP, and a
replacement may inherit an address. Never join records using an IP alone.

Align attributes with [OpenTelemetry service identity](https://opentelemetry.io/docs/specs/semconv/resource/service/).
Keep environment as a separate catalog partition. Resolve references within
that partition unless an explicit cross-environment contract allows otherwise.
Allow managed databases, message brokers and external APIs to appear without
running a Skifflet agent. Mark their source and coverage.

### Describe the consumer contract

Illustrative declarations for one trust domain. The format remains open.
Each reference inherits the consumer's domain and environment.

```yaml
environment: prod
services:
  - name: shop/payments
    provides:
      - {name: charge, type: request, protocol: https}
  - name: shop/cache
    provides:
      - {name: session, type: request, protocol: redis}
  - name: shop/checkout
    uses:
      - operation: place_order
        target: shop/payments
        interface: charge
        criticality: required
        on_unavailable: reject_payment
      - operation: place_order
        target: shop/cache
        interface: session
        criticality: optional
        on_unavailable: bypass_cache
```

Criticality applies to an operation. Checkout may still serve its catalog
while it rejects a charge. Only an explicit startup condition could delay
startup. Such a condition would require a deadline, cycle detection and an
on-timeout policy. A runtime dependency alone never restarts a consumer.
The application owns the fallback. The catalog describes it for operators.

### Map a Compose project without inventing contracts

Use the [scoped project and service key](0029-compose-project-lifecycle.md#map-project-and-runtime-identity)
for local identity. Keep replica slots distinct. Store startup conditions,
network aliases and declared ports as configuration facts. A standard
project can populate inventory without Skifflet-specific extensions.
It may lack an operation contract. Report that gap and leave criticality
and application fallback unspecified.

A container restart preserves its container ID and creates a new Instance.
Publish only confirmed [endpoint bindings](0028-networking-and-ports.md)
for the new attempt. Retain the old traffic as history.

### Reconcile host reports

Use one logical reporter per scoped host. The [controller](0003-runtime-boundary.md)
owns local reconciliation. A bounded, independently disposable reader
exports the [versioned view](0023-versioned-catalog-reports.md).
Publish a snapshot on connection, then changes with a reporter generation,
sequence number and Instance ID. Authenticate each reporter and limit its
writes to its own host. The collector assigns lease deadlines using its clock.
Ignore older generations and duplicate updates without extending the lease.
After a gap or outage, require a fresh snapshot of reconciled host state
before claiming complete coverage. A late removal may retire only the
matching Instance and invocation. Validate bindings across snapshots and
changes. Quarantine any attempt to assign an existing Instance to another
invocation, even when the incoming snapshot is internally unique.

Record [process liveness](0004-supervision.md), Interface readiness, draining,
report freshness and reachability from a caller as separate facts. An expired
lease makes the current state of the Instance unknown. Keep its last known
placement with a timestamp. Do not report a crash, erase the contract or
initiate a restart. A draining replica can remain healthy while finishing
current requests.

### Compare observations with declarations

Prefer correlated client and server spans for calls. Treat proxy, load balancer
and socket metadata as supporting evidence. Keep unresolved targets explicit
when NAT, address reuse or a shared proxy obscures the destination. Distinguish
attempts from successes. For messaging, track producer, destination and
consumer separately. Evidence that both clients use a broker does not establish
that one consumes the other's messages.

| Evidence in a time window | Catalog interpretation |
| --- | --- |
| Declared and observed | Show recent usage and failures beside the contract. |
| Observed only | Offer a candidate for owner review. Never infer criticality or grant access. |
| Declared only | Show last seen and coverage. Sampling, idle jobs and fallback paths can hide valid dependencies. |
| Source stale or attribution ambiguous | Preserve uncertainty and show which evidence is missing. |

Store bounded aggregates with source and timestamps. Exclude request bodies,
headers, credentials, query strings and message contents. Authorize readers
per trust domain and environment. Follow the [isolation boundary](0006-isolation.md).
Changes in observed traffic cannot rewrite declared intent.

### Keep the catalog out of the request path

Initially answer inventory, drift and impact questions only. Existing DNS,
proxies and service registries continue routing traffic. A later discovery
adapter could publish ready, reachable endpoints through a local cache or an
existing registry. It would need a separate decision on expiry, authorization,
network reachability, client retries and fallback when the registry is offline.

The catalog supplies a snapshot of contracts, placements and observations.
[ADR 0009](0009-consumer-reachability-and-impact.md) proposes how to interpret
that snapshot for each caller and operation. A host reports readiness for
an Interface. A caller may still have no usable path to it. Keep that
distinction when comparing a proposed drain with the current state. An
impact assessment must never change a lease, a route or a running workload.

## Alternatives and consequences

- Compose metadata can seed declarations, but aliases and startup checks
  cannot establish a live call graph. See [Compose startup order](https://docs.docker.com/compose/how-tos/startup-order/).
- An existing registry such as [Consul](https://developer.hashicorp.com/consul/docs/discover)
  can supply membership and health. Reuse it where available. Contract
  criticality and actual traffic still require independent evidence.
- [Trace-derived graphs](https://grafana.com/docs/tempo/latest/metrics-from-traces/service_graphs/)
  reveal real calls but may miss infrequent, unsampled or uninstrumented paths.
- A mandatory proxy per workload would put a new component in the data path.
  The proposed observer avoids that cost at the expense of incomplete coverage.

## Validation and rejection criteria

Review these cases independently of the [single-host evaluation](0007-evaluation.md).
Use synthetic replay for multi-host cases and test local independence
separately with the reader disabled, online, disconnected and stalled.

1. Drain payments on B while C remains ready and reachable from A. Report
   reduced redundancy and one eligible Instance. Preserve the Dependency.
2. Lose B's reporter instead. Mark B unknown. If C also stops reporting,
   show unknown availability. Never convert silence into confirmed failure.
3. With fresh reports, mark both replicas unready. Report payment risk while
   preserving the cache fallback. Keep sandbox and production isolated.
4. Replay old events after a replacement reuses the address. The previous
   invocation must never remove the replacement or inherit its traffic.
5. Observe an undeclared call, then remove trace coverage. Retain the candidate
   with its last-seen time. Do not edit the original contract.
6. Disconnect the catalog. Workloads and existing routing must continue without
   consulting it. Reconnect and reconcile without duplicate instances.
7. Advertise two addresses for one replica and two interfaces with different
   readiness. Count the replica once for each eligible interface. A healthy
   unrelated interface must never clear a payment warning.
8. Replay a duplicate renewal and leave a sequence gap. The duplicate must
   not extend the lease. Mark coverage incomplete until a fresh snapshot.

Reject the design if it requires synchronous catalog access on a request,
changes workload behavior on telemetry loss, mixes environments, or presents
an inferred relationship as an approved dependency.

## Outcome

Open for review. [Stage 6](../../experiments/stage6/results/README.md)
observed a real replacement without changing the surviving peer's IDs.
[Stage 7](../../experiments/stage7/results/README.md) replayed simulated
reports independently. [Stage 11](../../experiments/stage11/results/README.md)
applied the [identity and uncertainty contract](0023-versioned-catalog-reports.md)
to fixed services on five hosts. Each caller supplied its own path evidence.
Automatic discovery of undeclared dependencies remains open.
