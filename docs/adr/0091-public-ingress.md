# ADR 0091 · Keep one public HTTPS origin available across a host outage

**Status** Proposed · **Date** 2027-01-01

## Context

The [guest trial](../../validation/hosted-site/failover/REPORT.md) kept
its Gateway on a third machine. The [Gateway trial](../../validation/hosted-site/gateways/REPORT.md)
used a client that knew two endpoints while both guests stayed online.
A browser visiting one hostname needs the edge to select a surviving
origin when an entire placement disappears. Neither earlier test
established that property.

## Decision under review

Use a dedicated, short-lived HTTPS hostname and a single immutable
synthetic site. The operator verifies authority over the zone, checks
for record conflicts and configures one temporary proxied record.
Freeze the hostname, tunnel, route and origin policy before measurement.
Leave the primary domain, existing tunnels and production traffic alone.

Place two complete serving stacks on separate physical parents. Each
Paçoca guest owns its Skifflet installation, disk, static workload,
local Gateway and outbound connector. Each Gateway must verify its
own local deployment and live owner. A replica cannot borrow its
neighbor's origin, controller, relay or disk. The outside observer
may collect evidence and request faults. It cannot forward client
traffic or decide which origin gets a request.

Use two connectors for one dedicated tunnel. The provider chooses
between connected replicas. [Cloudflare's replica model](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/tunnel-useful-terms/)
does not promise even distribution. Check each path in isolation
before the paired run. Require fresh local readiness before connecting
and withdraw the connector on loss of readiness. A connected tunnel
alone cannot establish application health.

Use a separate, deny-by-default public handler. Accept only the
verified hostname and a bounded GET for the fixture. Issue a fresh
local site read per request, verify its content and current binding,
and return only the reviewed content and opaque trial evidence.
Disable caching. Bind each response to a fresh challenge. Refuse bad
authority, unexpected paths, methods and malformed challenges. Never
forward user-selected targets, client headers or request bodies. Do
not expose the synthetic Gateway API, control socket, catalog, status,
metrics, credentials or host identifiers. This is an isolated trial
under [ADR 0083](0083-hosted-site-boundary.md).

Keep the site unprivileged, read-only and offline with half a CPU,
64 MiB and 32 tasks. Give each guest one vCPU, at most 1 GiB of RAM
and its existing 3 GiB disk without formatting. Keep connector credentials
ephemeral and outside the workload. Retain zone management credentials
only on the operator side. Allow only the connector's required outbound
[transport and resolution](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/tunnel-with-firewall/).
No inbound host publication, shared folders, enrollment or real data.
Verify resource headroom before boot, monitor from outside the guests
and abort on reserve loss. Maintain at least 3 GiB available per parent.

## Failure domains

Record the tested boundary explicitly in each report.

- **Complete guest loss** removes the guest, site, Gateway and connector
  together by cutting virtual power. Its physical parent remains online.
- **Physical parent loss** requires independent evidence of abrupt loss
  of the entire machine, including the hypervisor and host networking.
  Require a separately authorized maintenance window, a disposable or
  vacated parent, verified local or out-of-band recovery and an operator
  able to restore it. Protect unrelated workloads and interactive sessions.
  A VM cut, connector stop, reboot or simulated route change cannot pass
  this gate.

Cut only one failure domain at a time. Confirm the other path is healthy
before each fault. Require recovery and independent verification of the
first placement before reversing direction. Stop on loss of supervision,
a second unexpected failure or inability to recover safely.

## Alternatives and consequences

Client-side selection excludes ordinary browsers. DNS replacement
during a fault depends on cached records and operator timing. A shared
third-machine proxy would add an ingress dependency. Replicated outbound
connectors avoid inbound publication but retain the provider, zone,
network and tunnel configuration as common dependencies. A failed
request during detection is still a client-visible failure.

## Validation and rejection criteria

1. Verify distinct placements, the same immutable revision and independent
   identities. Test both origins, TLS validation, denied routes and
   loss of local readiness. Verify that an ordinary browser can load
   the site without a helper, custom DNS, private network or retry code.
2. Use one outside observer with a fixed HTTPS origin, fresh challenges
   and one monotonic clock. Start one GET per second with a bounded
   deadline. Log every result including timeouts, TLS and HTTP failures,
   wrong bodies and stale evidence. Disable redirects, retries, caches
   and alternate destinations. Separate browser checks from timed reads.
3. Record the final verified responder before each cut. Exercise loss
   of a serving path in each direction and independently confirm power
   loss. A cut of an idle replica alone cannot demonstrate handoff.
   Require a verified survivor response within 15 seconds of confirmed
   loss and at least 30 consecutive successful reads spanning 30 seconds
   while the target remains off. Reject a missing observation, a gap
   over three seconds or a response from a retired owner.
4. Require fresh boot and ownership on return, preserved installation
   and deployment, verified connector recovery and a successful public
   read from the recovered placement within 180 seconds of starting it.
   Verify normal browser access after recovery. Report observed recovery
   separately from uninterrupted service. Require zero failed logical
   reads for the latter. Keep failed attempts in the report.
5. Test absence of both origins separately. Require an explicit failure
   without cached site content. Remove the temporary route and DNS record
   by verified identity, revoke credentials and retire the trial tunnel.
   Verify cleanup, power off the guests and restore media. Keep raw logs
   private and publish anonymized replay evidence.

Public reads cannot qualify writes, fencing, customer domains or paid
hosting. Keep the [joint acceptance gates](../../validation/hosted-site/acceptance.md)
open until independently demonstrated.
