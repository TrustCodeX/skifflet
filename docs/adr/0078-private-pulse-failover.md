# ADR 0078 · Route a synthetic HTTP workload across two private hosts

**Status** Proposed · **Date** 2026-12-31

## Context

[ADR 0077](0077-persistent-http-pilot.md) measures a single node using a
loopback-only listener. The second trial asks whether a client can keep
the same private address when either application path stops responding.
Each replica has its own synthetic counter and serves the same image
digest. Request counts can differ or reset and have no persistence contract.

## Decision under review

Keep a dedicated engine, pinned offline project, read-only root, resource
limits and independent probe on each application host. Separate the HTTP
data path from the engine socket. Expose only fixed read operations through
a dedicated authenticated relay on the private overlay. Authorize a single
balancer identity. Keep the application inside its existing private network.

Place a loopback-only HTTP entry point on an independent third machine.
Alternate requests between healthy replicas. Check HTTP status, response
shape and replica identity with a timeout. Remove a failed route, retry a
synthetic GET at most once on a different healthy path, then return 503 if
neither path works. Require consecutive successes for readmission. Never
replay arbitrary traffic. Count each route, retry, error and health change.
Record the intervention in the pre-existing measurement window.

### Discover instances through the Service Catalog

Keep relay trust and workload membership separate. An operator enrolls
authenticated host identities and maps a single local Compose service to
a scoped HTTP interface. A relay address alone grants no traffic. Use the
[read-only catalog](0008-live-service-catalog.md) and the
[host receiver](0023-versioned-catalog-reports.md) for the eligible set.
This is instance discovery within enrolled hosts. It does not enroll hosts.

On each node, a separate network-isolated collector may run only the fixed
Compose status query for the configured project. Publish a bounded snapshot
of the service revision, invocation, live instance, verified loopback binding
and interface readiness. Keep the engine socket, environment, storage, logs
and raw command output away from both relay and balancer. A local owner
explicitly permits admission while the mapped instance is ready. The trial
has no administrative drain protocol.

Collect snapshots asynchronously over the same mutually authenticated
connection policy. Bind each reporter to the authenticated peer. Never dial
an address supplied in a report. Reject unsupported scope, identity drift,
conflicts and incomplete evidence. Bound freshness at the sender and
receiver. Duplicate reports cannot renew leases. Unknown or stale evidence
withdraws the route even when HTTP still works. A replacement must pass
two fresh caller-side probes. Keep service discovery off the request path
and independent of application startup and supervision.

## Alternatives and consequences

A balancer on one application machine loses its endpoint with that machine.
Two separate client addresses require client-side selection. A third host
keeps the endpoint stable through an application failure and is itself a
single point of failure. Public routing, automatic balancing of other
projects, state replication and control-plane changes remain out of scope.
Stop the entry point before the relays to return to local probing.

## Validation and rejection criteria

Check alternating responses and bounded response times. Isolate each relay
individually, require successful responses from its peer, restore the path
and confirm automatic readmission. Test total outage and malformed
responses in an isolated test. Reject traffic from untrusted peers.
Stop if the original application must be restarted or if host networking
or an existing listener needs to change. Relay isolation simulates a path
failure. It does not establish behavior during a host reboot.

Interrupt the collector on each host separately while its application and
relay continue serving. Require withdrawal on expiry, successful calls via
the peer, then rediscovery of the original instance and automatic balancing
after two probes. Test stale, conflicting, unready and replacement reports
in isolation. Preserve the single-host measurements and record the change
in observation traffic.

## Outcome

The proposal remains open. In the initial fixed-route trial, both 15-second relay
interruptions recovered automatically. The peer served all 95 requests
during withdrawal. All 133 synthetic requests across the two observation
windows returned HTTP 200, including two that used a retry. Both workload
identities stayed unchanged. Separate local tests covered invalid payloads,
stale evidence and total outage. The balancer remains a single point of
failure. These observations give no availability guarantee.
