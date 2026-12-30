# ADR 0028 · Separate project networking, service discovery and host publication

**Status** Proposed · **Date** 2026-12-28

## Context

The [counter project](0025-compose-compatibility.md#first-acceptance-project)
expects web to reach the database by service name. The host reaches web
at `127.0.0.1:18080`. The database has no published port. A DNS answer,
a host binding and a verified application response each answer a different
question for the [consumer model](0009-consumer-reachability-and-impact.md).

## Decision under review

Target a single Linux host first. Give the controller ownership of network
objects, attachments, DNS registrations and port reservations. A bounded
privileged helper applies reviewed changes. The [launcher](0003-runtime-boundary.md)
receives the prepared namespace and verified runtime settings. Keep the
catalog out of forwarding, name resolution and admission.

### Resolve service names inside the right network

- Follow [Compose networking](https://docs.docker.com/compose/how-tos/networking/).
  Resolve the implicit project default and explicit [network declarations](https://docs.docker.com/reference/compose-file/networks/).
  Preserve explicit names, project ownership, external references and
  internal-network restrictions. Refuse a missing external network.
- Allocate one endpoint per attachment. Scope service names and aliases
  to the shared network. Support multiple replicas without assuming a
  stable IP or a deterministic answer for a shared alias. A client must
  be able to resolve the name again after recreation.
- Keep container and host ports independent. Project peers use the target
  port on a shared network. Neither image metadata nor `expose` creates a
  host publication. A missing publication alone proves nothing about
  reachability through another path.
- Evaluate a local bridge with isolated namespaces and scoped DNS first.
  Treat IP address management, static addresses, multiple networks,
  custom drivers, host networking and namespace sharing as separate
  compatibility rows. Never fall back to the host namespace.

### Reserve and publish ports

Normalize the short and long forms of `ports`. Preserve the requested
target, published port or range, host address, address family, protocol
and mode. Follow the selected [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/)
profile for omitted addresses. Show the resulting exposure in the plan.
Reject policy conflicts explicitly. A loopback request must never become
a wildcard binding.

1. Validate address availability, protocol and network mode. Account for
   wildcard overlap, dual-stack behavior, TCP versus UDP and conflicts
   with existing host listeners. Reserve the actual dynamic port through
   the selected backend. Avoid a check followed by an unprotected bind.
2. Persist ownership and the intended mapping before installing forwarding.
   Associate rules with the exact container generation, invocation and
   endpoint binding. Confirm the resulting address and port before
   returning them to the client. Never rewrite unrelated host rules.
3. If any mapping fails, release only reservations and changes made by this
   attempt. Preserve existing listeners. On recovery compare recorded
   ownership with observed rules and attachments before repair or removal.
4. Withdraw stale DNS and forwarding entries by binding identity. A late
   exit cannot free a replacement's port. Remove only unused project-owned
   networks on teardown. Preserve externally managed networks.

Publish the verified mapping as scoped [endpoint metadata](0023-versioned-catalog-reports.md).
Use distinct bindings for the internal service address and the host-facing
route. Neither implies readiness or consumer authorization. A Mac profile
also needs explicit host-to-guest forwarding and independent checks on
both sides of the VM boundary.

### Separate the first network claims

The [OCI project trial](../../validation/v0120/RESULTS.md) exercised a
single guest listener. [ADR 0056](0056-project-network-policy.md) proposes
multiple attachments and publications. Require separate evidence for
peer DNS, listener exposure and controlled egress. Importer connectivity
grants no outbound access to a service.

## Alternatives and consequences

Kernel forwarding can avoid a resident process per mapping but needs
careful ownership and recovery of host state. A userspace proxy simplifies
some forwarding paths and changes process count and source-address
behavior. Compare both against the same exposure tests and host-cost
budget. Disable an unsupported backend without changing existing bindings.

## Validation and rejection criteria

On isolated hosts compare service-name lookup from a peer, an unrelated
project and a client on a second network. Test loopback and wildcard
publication, TCP and UDP, IPv4 and IPv6, ranges, dynamic allocation,
collisions and scaled replicas. Use an independent test peer to check
that a loopback-only port stays private. Recreate the backend, reuse the
address, interrupt rule installation and deliver a delayed removal.
Reject cross-project leakage, an unrequested listener, a leaked rule,
a false reachability claim or a dependency on a running catalog.

## Outcome

Open for review. [Restricted Mac egress](0019-macos-alpine-egress.md)
provides no evidence for inbound ports. The [isolated Linux preview](0042-isolated-network-preview.md) proposes
a separate experiment with fixed endpoints and guest loopback publication.
Ordinary runs remain offline. This proposal alone grants no permission
to change a host.
