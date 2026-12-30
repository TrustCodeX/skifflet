# ADR 0056 · Scope DNS, port publication and egress to network attachments

**Status** Proposed · **Date** 2026-12-30

## Context

The [Linux application network](0049-application-network.md) and
[Compose exercise](0050-oci-compose.md) demonstrated a private service
name and a single guest loopback listener. A proxy and API can share a
front network while only the API and its stores share a back network.
Publishing an HTTP endpoint must leave the database private.

## Decision under review

Extend [network ownership](0028-networking-and-ports.md) to several
[concurrent projects](0055-concurrent-compose-projects.md). Start on a
single Linux host with isolated IPv4 networks and explicit TCP publication.
Authorize network membership, host listeners and outbound access
independently. A project file requests capabilities. The operator grants
each capability and its limits.

| Object | Owner and lifetime |
| --- | --- |
| Network | Controller assigns a network ID, project owner, address pool and internal flag. Retain while referenced. |
| Attachment | One workload interface per network and invocation. Reserve its address before launch. |
| DNS entry | Register the service key and declared aliases against a live attachment. Withdraw by binding ID. |
| Host publication | Reserve each effective host address, protocol and port for a specific target and owner. Activate only after checking the backend. |
| Egress grant | Bind an approved destination set, protocol and expiry to one attachment. Loss of enforcement closes access. |

### Resolve names from the caller's network

Use the caller's verified attachment set to answer DNS. Never leak names
between projects. Only return addresses on shared networks. Reject
ambiguous aliases in the first profile. A dual-attached service must not
enable packet forwarding between networks. Its own application can still
relay traffic, so review dual membership as a separate capability.
Neither a DNS answer nor an open listener proves an operation succeeds.

### Apply publication and egress separately

1. Admit multiple explicit unprivileged loopback ports. Keep target and
   host port independent. Reject omitted host addresses that would imply
   broader exposure, wildcards, unsupported address families, ranges,
   UDP and host networking before launch. Never silently narrow or widen
   a request. Reserve the complete set against real listeners and other
   projects. On conflict unwind only the new reservations.
2. Deny outbound traffic by default. An internal network cannot receive
   an internet grant. For a separate opt-in trial, admit bounded HTTPS
   to reviewed public destinations through an enforceable gateway.
   Confine resolution to that gateway, revalidate each connection and
   reject unauthorized redirects, local, private, metadata and control
   endpoints. No fallback to host DNS, default forwarding or an
   unrestricted route. Registry importer access remains independent.
3. Persist intended ownership before programming a backend. Compare
   actual listeners, routes, DNS and grants after interruption. Withdraw
   stale forwarding before reassigning an address. Expire grants even
   when the controller is unavailable. Preserve unrelated host rules.
4. Report the internal and published routes as different catalog bindings.
   A failed probe, an expired observation and an explicit policy denial
   have different meanings for [caller impact](0009-consumer-reachability-and-impact.md).

## Alternatives and consequences

An unrestricted bridge reduces setup but loses the offline default.
A fixed relay per project simplifies cleanup but limits topology and
port choice. Per-attachment policy increases state and demands independent
checks of actual packet paths. Disable new exposure when a backend
cannot prove isolation.

## Validation and rejection criteria

Use a front proxy, dual-attached API and private database. Publish two
loopback endpoints. Check DNS and TCP from each caller, including a second
project with identical aliases. Prove the proxy cannot reach the database
directly. Recreate the API, replay a stale withdrawal and collide on the
second port. Check that an existing listener survives and the first new
reservation is released. Test egress separately under explicit approval,
including expiry and loss of the gateway. Reject any unauthorized path,
stale answer beyond its lifetime, leaked rule or orphaned listener.

## Outcome

The [Linux v0.18 preview](../../validation/v0180/README.md) exercises
a bounded subset of this proposal. The decision remains under review.

Two private segments and several loopback TCP publications were
exercised with overlapping names. Outbound access stays disabled. A
separate gateway trial still requires review.
