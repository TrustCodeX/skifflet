# ADR 0049 · Connect application containers on a private network

**Status** Proposed · **Date** 2026-12-29

## Context

[ADR 0042](0042-isolated-network-preview.md) demonstrated discovery and
loopback publication for fixed roles. The public OCI jobs in
[ADR 0048](0048-application-profiles.md) still run offline. Connecting
two independently launched applications requires the same lifecycle
guarantees without selecting a program or protocol by image name.

## Decision under review

Implement a bounded Linux subset of [ADR 0028](0028-networking-and-ports.md).
Keep ordinary runs offline. Require explicit operator policy and an explicit
run request to join one private network. Use one DNS label per attachment.
Validate the label, network and optional publication at the controller,
including requests that bypass the CLI. Persist them in the receipt input.
Changing any of them under an existing key must conflict.

### Separate lifecycle from addressing

The controller owns a network generation and at most two endpoint leases.
Key each lease by invocation. Create the bridge and veth links outside
the initial network namespace. Validate namespace identity, workload
identity and absence of an uplink or default route before releasing
the application. Keep the guest's forwarding and firewall policy intact.
Only the isolated profile may open IPv4 stream and datagram sockets.
Keep raw sockets, network administration, host networking, host mounts
and credentials unavailable.

Give the application a private resolver configuration without modifying
the image store. Answer local IPv4 queries from registered endpoints.
Never forward unknown questions. Remove registrations on endpoint loss.
A replacement must register under its own invocation. The catalog stays
outside the request path. Distinguish registration, binding and verified
application reachability as in [ADR 0009](0009-consumer-reachability-and-impact.md).

### Publish a single guest TCP port

Allow one explicit mapping from guest IPv4 loopback port 18080 to an
unprivileged container TCP port. Reserve the real listener exclusively
before accepting the request. Hand that socket to a bounded, unprivileged
relay in the isolated network. Keep the upstream address and port fixed
for the lifetime of the lease. Expose requested and active publication
separately. A private peer must work without a published port.

Stop serving DNS and relaying on controller loss. Reconcile affected
invocations on restart. Never reconstruct an active attachment from a
historical address, PID or receipt. Release only resources owned by the
corresponding invocation and remove the private network after the last
endpoint leaves.

## Alternatives and consequences

Static host entries cannot demonstrate DNS withdrawal. Using host
forwarding and shared firewall rules would expand the failure domain.
A userspace TCP relay adds copying and connection limits. This preview
excludes external access, multiple networks, replicas, wildcard binds,
IPv6, UDP publication, arbitrary host ports and Compose orchestration.

## Validation and rejection criteria

Use a fresh Linux amd64 deployment and the reviewed Node.js and Python
Alpine digests. Keep the importer under 2 GiB and any registry HTTPS
exception scoped to its UID and timed destinations for at most 120 seconds.
Verify the firewall baseline before starting applications. Keep both jobs
at UID 65532 with read-only roots, no effective capabilities, seccomp,
no new privileges and at most one CPU, 256 MiB and 64 tasks each.

Have a Node.js HTTP API query a Python service backed by in-memory SQLite
using synthetic data. Verify private DNS, denial of unknown names,
peer traffic without publication, the actual loopback response, collision
handling, withdrawal, replacement and controller loss. Audit guest links,
routes, firewall, namespaces, listeners, ledger and helpers after cleanup.
Reject any unexpected exposure, stale answer, leaked resource or false
claim of an active binding.

[ADR 0050](0050-oci-compose.md) proposes project ownership of these attachments for Compose services.

## Outcome

Open for review. No release, reboot or change to the Mac client is proposed.
