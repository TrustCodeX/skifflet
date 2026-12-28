# ADR 0009 · Evaluate reachability and change impact from the consumer's perspective

**Status** Proposed · **Date** 2026-12-27

## Context

Every checkout replica can reach the payment service on host B. Host C
also runs a healthy payment replica, but its network policy allows only
some callers. If an operator drains B, which checkouts could still place
an order?

[ADR 0008](0008-live-service-catalog.md) defines the identities, contracts
and evidence available to the catalog. This proposal defines two questions
a reader can ask of that evidence.

- **Explain** which paths a consumer can use for an operation now and why.
- **Assess impact** by comparing that answer before and after a hypothetical
  change, including effects on upstream callers.

## Decision under review

### Ask from a specific caller

Evaluate a declared Dependency for a consumer Service, operation, caller
Instance and target Interface at a stated time. Include the caller's network
scope, resolver view, routing policy and authorization context. Record the
relevant policy revisions without retaining credentials. Apply the catalog's
[access and environment boundaries](0006-isolation.md#protect-service-identity-and-observations)
before answering either question.

The service owner declares the contract and fallback. The network operator
describes intended paths, including intermediaries and alternate routes.
Telemetry sources report what they observed and from where. The catalog
derives a read-only answer. Group callers only when the evidence covers the
same paths under equivalent conditions. Preserve any differences in the
service summary.

For example, a website might expose HTTPS through a gateway that forwards
to a loopback listener on the origin host.

| Observation | What it establishes |
| --- | --- |
| The local health check passes. | The listener answers on loopback. Public access remains unverified. |
| A public client completes an HTTPS request through the gateway. | That route worked for that client at that time. |
| A monitoring agent gets a refusal at the host's private address. | If only the gateway is intended, flag the misconfigured check. The refusal says nothing about the gateway path. |
| Another client still resolves the previous address. | Its destination differs. Keep its result separate until the intended route is verified from that context. |

For a [Compose project](0028-networking-and-ports.md), a peer using
service DNS and a host client using a published port have different
paths. Losing the publication can leave the internal path intact. A
`service_healthy` startup condition supplies no caller-specific proof.
Keep both answers unknown until the relevant evidence is available.

### Keep evidence attached to the path

Record the source, observation time, validity interval, caller, destination
binding, path and outcome for each piece of evidence. Distinguish resolution,
connection, TLS, authorization and application results. A successful TCP
connection alone cannot establish access to an authenticated HTTPS interface.
A business rejection such as a declined card can still demonstrate a working
call to `charge`.

| Path result | Required evidence |
| --- | --- |
| Reachable | A current successful interaction or equivalent authorized check covers the intended interface and caller context. |
| Unreachable | Current evidence rules out this path for that caller, for example an explicit policy denial. Record the failing stage and reason. |
| Unknown | Evidence is absent, expired, contradictory, ambiguous or too weak to decide. A single timeout is insufficient. |

The operator sets freshness limits for each evidence source. Expire path
observations independently of host leases. A route change, replacement
Instance or new endpoint binding invalidates any inference that depended on
the previous one. Keep the last observation and its age visible. A successful
call through a proxy can establish access to the Interface while leaving the
serving Instance unknown. Never credit every backend with that success.

### Compare two views of one snapshot

1. Freeze the catalog revision, evaluation time, declarations and evidence.
   Identify the requested change and the callers in scope. Report missing
   coverage, including gaps in host reports or route inventory.
2. For each Dependency, count distinct provider Instances eligible for **new**
   requests. Require fresh host coverage and an unexpired Instance lease,
   confirmed liveness, a ready target Interface, confirmed acceptance of
   new work and at least one reachable intended path to that Instance. Count a
   replica once even if it has several addresses. Report excluded and unknown
   candidates separately, with reasons.
3. Apply the proposed change to a copy. A host drain excludes its Instances
   from new work. In-flight requests may continue. Invalidate paths that rely
   on a removed intermediary. Recompute using the same time and evidence.
   Do not assume a new route, successful failover or sufficient spare capacity.
4. Compare each operation's dependencies. Show the current and projected
   candidates, changes in redundancy, remaining alternatives and uncertainty.
   Separate existing failures from failures introduced by the change.

An absent readiness observation differs from an explicit refusal of new
work. In the [versioned report](0023-versioned-catalog-reports.md), missing
readiness or drain evidence leaves an otherwise viable candidate unknown.
A healthy sibling Interface cannot fill the gap.

One eligible replica establishes a remaining path for that Dependency.
With none confirmed, report **unknown** if a possible path remains unresolved.
This includes an opaque gateway whose backend survival cannot be determined.
An operation is **blocked** for a caller when at least one required Dependency
has no viable path and complete evidence rules out all its declared
alternatives. Otherwise, any unresolved requirement leaves the operation's
availability unknown.

These predictions concern new requests under the stated assumptions. The
operator decides whether to proceed. The assessment cannot block a deployment,
drain a host, restart a consumer or change routing.

For an optional dependency, show the declared fallback and potential
degradation. The application owns the fallback. Its success needs separate
evidence. A dependency on payments for `place_order` says nothing about
`browse`.

### Follow declared operations upstream

Trace affected dependencies back to callers. For example, if `store.buy`
requires `checkout.submit` and the owner maps `submit` to `place_order`,
evaluate which checkout replicas the store can reach and which of those
can still charge. Losing one checkout replica need not block the store.
If the mapping is missing, report potential impact and stop that branch.
Keep observed-only calls as review candidates and exclude build-time links.

Track each operation and caller context along the current path. Stop at a
repeat and mark the cycle. Evaluate independent alternatives separately.
Leave unresolved paths unknown. Show the chain of evidence so an operator
can challenge the conclusion.

### Worked example

Assume a complete inventory of two ready payment Instances, one each on B
and C. Three checkout replicas on A, D and E can reach B. The table shows
the predicted effect of draining B on `checkout.place_order` at a single
snapshot. Each row describes one caller's view of the same `charge` Interface.

| Caller | Evidence for C | Eligible before | Eligible after | Projected impact |
| --- | --- | --- | --- | --- |
| A | A recent charge reached C. | B, C | C | Reduced redundancy. Remaining capacity is unknown. |
| D | Current policy denies D's only route to C. | B | None | Blocked for D. The contract has no alternate payment path. |
| E | E's last successful check expired. | B confirmed, C unknown | C unknown | Unknown for E. The last confirmed path would disappear. |

If B is already draining, a proposed drain of C would remove A's last
eligible replica. D would already be blocked. A report for that second
change might read as follows. The format is illustrative.

```text
Proposed change    Drain host C while B is draining
Caller             checkout on A
Operation          place_order
Required           payments.charge    C -> none     Blocked
Reason             B is draining. C is the last reachable replica.
Optional           cache.session      unavailable   Unchanged, bypass_cache declared
Observed only      risk-api           undeclared    Owner review needed
```

## Alternatives and consequences

A global healthy replica count is cheap to maintain but gives A, D and E
the same answer. A central probe adds path evidence for its own network.
Probing every caller and destination would add traffic, require permissions
and still miss some application behavior. Prefer existing observations and
approved checks. Accept explicit gaps in coverage.

Per-caller evidence costs storage and review time. Retain bounded summaries
under the [catalog's evidence rules](0008-live-service-catalog.md#compare-observations-with-declarations).
If the model proves unreliable, withdraw the derived assessment and keep the
underlying facts available. Routing, supervision and recovery continue
independently of the catalog.

## Validation and rejection criteria

Replay the worked example at a fixed time. The following variations are independent
of the [single-host experiment](0007-evaluation.md).

1. Give C two addresses. A still counts one remaining Instance. Reuse one
   address for a replacement and require fresh evidence for that binding.
2. Expire C's host lease while A still records a successful call. Preserve
   the observation. C's readiness is unknown, so A loses its confirmed
   post-drain candidate. In a separate case, keep C's lease fresh and expire
   A's path evidence. The result must also be unknown.
3. Route A's calls to both payment replicas through a single gateway on B.
   Draining B removes A's route to C as well. Explain that shared failure.
4. Give the store a verified route to A alongside D. Show its remaining
   path through A. Add a dependency cycle and an undeclared call. Terminate
   the traversal without promoting either into a confirmed failure.
5. Disconnect the catalog. No running workload, routing rule, fallback or
   maintenance action may change as a consequence.

Reject this design if it hides a blocked caller behind a service average,
converts missing evidence into a confirmed outage, leaks another tenant's
topology or requires synchronous catalog access to serve a request.

## Outcome

Open for review. The [stage 7 matrix](../../experiments/stage7/results/impact.csv)
contains 92 assessments from 23 synthetic scenarios. In the gateway case,
losing B removes A's path to C and blocks the upstream store. The
[replay](../../experiments/stage7/results/README.md) used seven modeled
hosts. [Stage 11](../../experiments/stage11/results/README.md) compared
frozen predictions with real checkout requests on five VMs. All eight
definite predictions matched. Four stayed unknown until fresh evidence
arrived. The trial covered one required payment dependency.
