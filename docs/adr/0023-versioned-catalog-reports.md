# ADR 0023 · Preserve identity and uncertainty in versioned catalog reports

**Status** Proposed · **Date** 2026-12-28

## Context

The [stage 6 projection](../../experiments/stage6/catalog.py) exposes
attempts, no endpoints and unknown readiness and drain state. The
[stage 7 model](../../experiments/stage7/reports.py) takes ready Interface
names and a Boolean drain flag. Its [evaluator](../../experiments/stage7/impact.py)
treats an absent name as explicitly unready. Converting unknown readiness
to an empty set would turn an evidence gap into an apparent outage.

There is also an identity gap. In the replay collector, a consecutive
upsert can replace the invocation of an existing Instance ID on the same
host. Uniqueness within the resulting snapshot misses the change. The
[Service model](0008-live-service-catalog.md#service-model) requires a
fresh Instance for a new start.

## Decision under review

### Define a read-only contract

Name the proposed contract `skifflet.catalog.host/v1`. Use it first for
offline export and replay. Identify the legacy stage 6 input separately.
Its numeric version alone does not identify this format. Preserve the
original fixtures. An explicit adapter must label unavailable facts.

| Record | Required meaning |
| --- | --- |
| Envelope | Schema, trust domain, environment, namespace, host, reporter generation, sequence, observation time, kind and coverage. |
| Attempt | Service key, immutable revision, workload, invocation, phase and optional confirmed Instance. Retain failed starts and terminal results as history. |
| Placement | Host, Service, revision, workload, invocation and Instance binding, liveness and drain state. |
| Interface observation | Instance, Interface, readiness, source, observation time and validity interval. |
| Endpoint | Interface, protocol, network scope, address, binding ID and validity interval. Record endpoint coverage independently of the list. |
| Receiver metadata | Receipt time, host coverage, individual placement expiry and immutable catalog revision assigned by the collector. |

Keep owner declarations and [caller path evidence](0009-consumer-reachability-and-impact.md#keep-evidence-attached-to-the-path)
as independent inputs. A host cannot grant access, declare another owner's
contract or prove a successful call by reporting a listening address.
Export only approved metadata. Exclude raw logs, environment values, request
contents and credentials. Enforce scope on ingestion and reads. Bound bytes,
rows and retained history. Refuse malformed or unsupported reports as a
whole. Never publish a partial snapshot as complete.

### Include Compose evidence in the existing report

Map an authorized [Compose Service](0029-compose-project-lifecycle.md#map-project-and-runtime-identity)
to a scoped Service key. Use the replica slot as a workload. Keep a
container generation as optional provenance, never as an Instance ID.
Do not export private paths, raw labels or resolved environment values.

A declared port is configuration. A confirmed [host mapping](0028-networking-and-ports.md)
and an internal network endpoint have different bindings. Emit only
verified bindings with a known Interface mapping. Otherwise leave coverage
incomplete. A container health result without an explicit Interface
mapping leaves that Interface's readiness unknown. On restart or recreation
require fresh evidence for the new Instance even if names and ports match.

### Preserve identity across revisions

For each scope, maintain immutable confirmed bindings in both directions.
An Instance identifies one invocation and a confirmed invocation identifies
one Instance. Host, workload, Service and revision must match that binding.
A reservation cannot create a placement. Keep retired bindings through
removals, snapshots and reporter restarts for the supported replay history.
Reject resurrection of a retired Instance. A collector lacking this history
must mark coverage incomplete until it can rebuild from trusted evidence.

Validate a candidate update against previous bindings and the entire
proposed view before committing it. A conflict from the authorized reporter
quarantines that update and marks the affected coverage uncertain. Preserve
prior facts without renewing their leases. Require reconciliation and a
fresh consistent snapshot. An unauthorized sender cannot change even the
coverage flags.

### Apply reports in order

Use one ordered stream per scoped host. Use a complete snapshot, a
single-placement upsert or a removal by full binding as the report kind.
The collector binds a simulated principal to each offline input. A future
network transport requires separate authentication and authorization review.

1. Start each increasing generation with a complete snapshot. Accept
   consecutive changes only after it. Ignore older generations and exact
   duplicates without renewal. Quarantine divergent content at the same
   current cursor.
2. A gap, overflow, disconnect or expired host report stops delta
   processing until a newer complete snapshot. Preserve the last view as
   stale. An incomplete export cannot remove omitted rows.
3. A valid snapshot replaces that host's current placements atomically.
   An upsert renews only the named placement. A removal must match the full
   binding. Consume an ordered stale removal without refreshing any lease
   or withdrawing a replacement. Retiring a placement proves no exit.
4. Use receiver time for leases. Expire each Interface observation and
   caller path independently. Never use replay time to refresh old traffic.
   Freeze the evaluation time and revision for both sides of a comparison.

### Carry uncertainty through impact analysis

Represent liveness as `live | stopped | unknown`, drain as
`accepting | draining | unknown` and readiness per Interface as
`ready | unready | unknown`. Omitted observations map to unknown. Keep
an explicitly empty contract distinct from an absent declaration.

For a new request require fresh placement, confirmed liveness, an accepting
replica, the requested ready Interface and a verified path for that caller.
An explicit exclusion can rule out a candidate. Otherwise missing facts
keep it unknown. Count each eligible Instance once. With no confirmed
alternative, [report blocked](0009-consumer-reachability-and-impact.md#compare-two-views-of-one-snapshot)
only if complete evidence rules out every alternative for a required
Dependency. Show the missing fact or source alongside an unknown answer.

## Alternatives and consequences

A list of healthy replicas is smaller but drops negative and unknown
evidence. Rebuilding only current placements loses identity history.
Retaining bindings costs space. Stop accepting new data at the replay
budget and report a gap. Keep the [local engine](0014-execution-observation-and-control.md)
independent of retention and backpressure.

## Validation and rejection criteria

| Input or change | Required result |
| --- | --- |
| Stage 6 failed start, exit 42, two replicas and replacement | Preserve attempts and the surviving peer. Invent no endpoint or reachability. |
| Same Instance, different invocation or the inverse, in a delta or snapshot | Quarantine the conflict even after removal or a generation change. |
| Drain B with C's readiness absent, then explicitly unready | A is unknown first. A is blocked only with complete exclusions in the second view. |
| Reuse an address, replay a removal, duplicate a renewal or lose a delta | No inherited path, withdrawn replacement or lease extension. Restore coverage only from a valid snapshot after a gap. |
| Replay the [23 scenarios](../../experiments/stage7/results/README.md) with explicit, labeled synthetic evidence | Preserve all 92 expected caller assessments and explain the gateway case. |

Reject false certainty, cross-scope access or changes to local execution.
A blocked reader must drop data within its budget and resynchronize.

## Outcome

Open for review. The [stage 10 trial](../../experiments/stage10/results/README.md)
verified local full snapshots through the CLI, identity checks in a bounded
receiver and all 92 synthetic caller assessments.
[Stage 11](../../experiments/stage11/results/README.md) authenticated five
fixture reporters with temporary certificates. A new invocation at the
same address inherited neither successes nor denials. Durable collector
history, operational identity management and transport for general
engine reports remain open.
