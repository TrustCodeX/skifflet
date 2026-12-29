# ADR 0042 · Isolate peer discovery from loopback publication

**Status** Proposed · **Date** 2026-12-29

## Context

The [storage preview](0041-linux-storage-preview.md) keeps every job offline.
A local application also needs a way for a client to find a service and
for an operator to reach that service from the guest. A successful DNS
query, an HTTP response from a peer and an HTTP response from the guest
are distinct observations under the [consumer model](0009-consumer-reachability-and-impact.md).

This experiment narrows [ADR 0028](0028-networking-and-ports.md) to one
temporary network and one optional publication on a disposable Linux
amd64 VM. Keep the catalog outside the data path.

## Decision under review

Use a fresh deployment, private state, a root-only Unix socket and the
reviewed offline Alpine image. Allow two fixed roles, a web service on
TCP 8080 and a short-lived client. Give each its own mount, PID and
network namespaces. Run both as UID/GID 65532 with no capabilities,
no new privileges, 64 MiB and 32 tasks each. Keep the startup deadline,
stop guard and at most two active workloads. Ordinary runs stay offline.
No arbitrary command, interface, address, DNS server, destination, host
path or forwarding rule may be selected by a client.

### Connect only the two endpoints

1. The controller records the role, network identity and requested
   publication with the invocation. Key retries replay that receipt.
   Permit one current invocation per role. Distinguish an old invocation
   from its replacement even when both use the same address.
2. A bounded helper creates a bridge in a separate network namespace.
   Connect the two endpoints with private veth pairs. Keep all links and
   connected routes outside the guest's initial network namespace.
   No uplink, default route, host forwarding changes, firewall changes,
   external resolver, shared folder or credentials. Refuse activation on
   incomplete setup. Never fall back to the host network.
3. Answer only the reviewed local service name over the isolated network.
   Do not forward unknown queries. Withdraw the record when its backing
   invocation is gone. A DNS answer describes registration. The client
   must independently verify an application response from the service.

### Publish one optional route

Request only IPv4 TCP `127.0.0.1:18080` in the VM, mapped to the current
web endpoint on TCP 8080. Never expose the client. Reserve the real socket
without port sharing and verify its address before reporting a binding.
Reject a collision without changing the existing listener. Omission must
leave the port closed even if a peer can use the service.

Use a bounded userspace relay for this trial. Limit connection lifetime,
bytes and destinations. Separate privileged link setup from request
processing. Preserve distinct peer and guest addresses in inspection.
Report the actual binding separately from requested intent and application
readiness. Deny stale operations by invocation identity. On controller
loss close the relay and expire discovery. Do not silently rebind a stale
mapping on recovery. Reconcile surviving workloads before reuse.

## Alternatives and consequences

A bridge in the initial namespace and kernel forwarding would change
shared host state. A userspace relay adds process and copying overhead
but can hold the exact listening socket without changing host rules.
A static hosts file cannot exercise DNS withdrawal. Multiple projects,
dynamic allocation, wildcard publication, IPv6, UDP publication, external
egress, shared writers, Mac forwarding and Compose execution remain
separate decisions. This experiment cannot establish Docker parity.

## Validation and rejection criteria

- Verify distinct namespaces, resource limits and absence of external
  routes. Check the guest interfaces, routes and firewall before and after.
- Observe a real DNS answer and HTTP response from the client. An unknown
  name must not resolve. A guest connection must fail before publication.
- Demonstrate collision handling with an existing loopback listener.
  Verify its original response after rejection. With publication enabled,
  inspect the actual bound address and query the guest loopback route.
- Stop and replace the service. Check withdrawal, fresh resolution and
  stale cleanup against the new invocation. Interrupt the controller and
  verify fail-closed behavior. Retain private evidence on any ambiguity.
- Audit receipts, workload and helper processes, units, timers, cgroups,
  namespaces, sockets and the cached image. Reject a leaked resource,
  incorrect exposure, host configuration change or unverified success.

## Outcome

Open for review. The trial requires explicit agreement on scope and
isolation under [ADR 0001](0001-record-decisions-first.md). No release,
guest reboot, external exposure or production migration is included.
