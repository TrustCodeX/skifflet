# Private HTTP discovery from the Skifflet Service Catalog

This bounded Python 3.11+ experiment connects the Linux preview's native
Compose catalog to the [stage 10 receiver](../stage10/receiver.py) and its
[stage 7 inventory](../stage7/reports.py). It implements a single synthetic
HTTP interface. The engine does not depend on the collector or the edge.

[Rolling upgrade procedure and native failover results](rollout.md)

The [persistent Rust gateway](../../validation/gateway/persistent.md)
subsequently replaced the Python edge in the private pilot. Both relays
and publishers still use the code here. The Python edge is retained for recovery.

## Flow

1. A network-isolated [publisher](publisher.py) runs a fixed local
   `skifflet catalog --project NAME --json` every four seconds. It selects
   the running web slot by project and service identity, pinned digest,
   live instance and invocation-bound loopback TCP publication to port 8080.
   It preserves the engine timestamp and rejects expired evidence.
   It atomically replaces a small file in a root-owned runtime directory.
   The publisher needs the local administrative socket. Its code only
   issues the catalog operation. The socket itself has no read-only ACL.
2. An unprivileged relay has a read-only mount of the export directory.
   It accepts only the designated edge peer over mutual TLS. The relay
   revalidates an allowlist of fields before serving a snapshot. The
   engine socket, project files and full command output stay private.
3. Each configured relay is a possible reporter. No reporter starts with
   an eligible replica. The edge pulls snapshots over authenticated TLS,
   checks scope and identity and converts the restricted wire projection
   to a complete `skifflet.catalog.host/v1` Frame for this slot. The receiver
   owns the ordered per-host inventory. Configuration identifies the relay
   transport and expected certificate name. A report cannot choose a
   destination or enroll another host.
4. The [membership adapter](membership.py) requires a valid endpoint and a
   ready interface in a frozen inventory. A local contract maps web/1 to
   pulse/http and permits this ready fixture to accept requests. No
   drain protocol is modeled. A 15-second limit applies both to sender
   evidence age and receipt leases. A monotonic deadline bounds reuse.
   Duplicate snapshots cannot renew the lease. The hosts need synchronized
   clocks. A new publisher process starts with a timestamp generation.
5. The [edge](pulse_ha.py) also checks the actual caller path every five
   seconds after the prior check completes. It validates HTTP status, body
   shape and replica identity. It requires two successes for each new
   binding and after withdrawal. Failed checks and unknown membership
   exclude the path. The handler uses local evidence only. It can retry a
   synthetic GET once through another eligible peer. Returning 503 means
   no usable route was found. It says nothing about the cause of the loss.

The public contract deliberately omits private paths, raw logs, environment
values, internal application IPs and keys. The source mapping and image
policy are operator-owned. A snapshot covers exactly one approved slot.
A missing or invalid observation means unknown availability. No discovery
claim is made about other projects or networks. Receiver history is bounded
to 256 identities per process. On edge restart, admission begins empty
and requires fresh snapshots and probes. Durable retirement history across
edge restarts, arbitrary workloads and redundancy of the edge are out of scope.

## Repeat offline

From the repository root, run the following commands without privileges.

```sh
python3 -B -m unittest discover -s experiments/catalog-balancer
python3 -B -m unittest discover -s experiments/stage7
python3 -B -m unittest discover -s experiments/stage10
python3 -B -m unittest discover -s experiments/stage11
```

## Reproduce on isolated hosts

Use a separately approved test environment under
[ADR 0001](../../docs/adr/0001-record-decisions-first.md). The examples
below use documentation addresses. Replace them with private lab addresses.
Use a third Linux host for the edge. Provide one running, non-root,
offline synthetic HTTP replica on each application host. The command
selects its identity A or B. Each listens on container port 8080 published
only on host 127.0.0.1:18080. Both GET /health and GET /pulse return a
JSON object with a matching node letter, nonnegative integer count and
uptime, and a six-character lowercase hexadecimal color.

On all three machines install membership.py, pulse_ha.py, the stage 7
reports.py and stage 10 receiver.py together in a root-owned
`/opt/pulse-catalog` directory. Put the exact `fixture/http@sha256:…`
reference in `/etc/pulse-catalog/image`. Prepare the following private
`/etc/pulse-ha/hosts.json` inventory with a unique TLS identity per relay.

```json
{
  "A": {"ip":"192.0.2.11","name":"a.example.invalid"},
  "B": {"ip":"192.0.2.12","name":"b.example.invalid"},
  "edge":"192.0.2.13"
}
```

Keep the private identity.key and identity.crt on each machine in
`/etc/pulse-ha`. Place only the explicitly trusted edge certificate in
each relay's peers.crt and only the trusted relay certificates on the
edge. Use dedicated certificates with the correct DNS names and TLS client
or server usage. Do not use a shared general-purpose trust store. Limit
the private listener on TCP 18443 to the edge. Configure IPAddressAllow
for each relay's edge peer or the edge's authorized relay addresses only.

On application hosts use a controller and CLI supporting [ADR 0079](../../docs/adr/0079-native-compose-catalog.md).
Install publisher.py alongside membership.py. Configure
`/etc/pulse-catalog/source.json` with host (A or B), project (the exact
Compose name) and image (the same approved digest
reference). Keep all configuration and unit definitions root-owned. Install
[pulse-catalog.service](pulse-catalog.service) and start it first. Verify
the projected instance and binding locally. The unit depends on the preview
installation layout. The collector starts without a network route and reads
only the configured project through the CLI.

Install [the service template](pulse-ha.service.example) as pulse-ha.service
with [relay.conf](relay.conf) or [edge.conf](edge.conf) as a systemd drop-in.
Set `Environment=PULSE_NODE=A` or B in each relay drop-in. Validate with
systemd-analyze, start the relays individually and verify their identities
before starting the edge. Use the following loopback endpoints on the edge.

| GET | Purpose |
| --- | --- |
| /catalog | Service, interface, receiver revision, per-source membership and eligible replicas |
| /status | Probe state, transitions, retry count and routing statistics |
| /metrics | Text counters and membership and health gauges |
| /pulse | Synthetic load with round-robin routing |
| /health | Reachability through a currently eligible path |

## Withdrawal test

Run `python3 -B exercise.py B` on the edge. After both paths are eligible,
stop only the B publisher for 28 seconds with a prearranged independent
restart. Verify local HTTP directly during expiry. Repeat with A only
after both have recovered. The sampler never stops a service. It counts
only requests bracketed by two catalog reads showing the same single
eligible peer during expiry. Keep raw observations private.

To revert on a host with a prior static relay deployment, restore the edge
first. Remove only the catalog drop-in, reload systemd and restart the
previous routing service. Verify it before reverting one relay at a time.
Disable the publishers only after all relays have reverted. Preserve the
original projects, engine units, policies, identities and ledgers.

## Original Compose status trial

Before switching to the native query, two Linux amd64 hosts ran the same synthetic HTTP image by digest with
different local revisions. A third host authenticated both relays. From an
empty inventory the edge learned two live instances and admitted both
after two HTTP probes. Each collection interruption lasted 28 seconds.
Direct HTTP still returned the correct identity 18 seconds into each
interruption.

| Publisher paused | Successful requests during the full test | Requests handled by the peer during expiry | Final eight responses |
| --- | ---: | ---: | --- |
| B | 98/98 | 45/45 | BABABABA |
| A | 97/97 | 37/37 | ABABABAB |

All 195 entry-point requests returned HTTP 200. Each path was withdrawn
once. The other replica served all 82 requests observed during expiry.
The sampler issued approximately two requests per second.
No retries or unavailable responses were recorded during the drills.
Both instances were readmitted without changing configuration. Engine and
workload identities remained stable. Replacing the routing helper required
a brief edge restart before sampling. Neither a host outage nor a production
workload was part of this test.
