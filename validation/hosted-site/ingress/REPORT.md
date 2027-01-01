# Public HTTPS failover during complete guest loss

**2027-01-01 · Lab only · [ADR 0091](../../../docs/adr/0091-public-ingress.md)**

The repeat met the guest-loss targets in both directions. The first
paired attempt failed qualification. Neither physical parent lost power.
Customer admission remains [blocked](../acceptance.md).

## Completed repeat

One observer used ordinary public DNS, verified TLS and a single fixed
hostname. The provider selected a connector. No retries, redirects,
DNS changes, alternate origins or client-side decisions were used.
Each synchronous origin check read the local catalog and the static
workload. A new challenge and an opaque boot label bound each accepted
response to its request and verified placement.

| Last responder cut | Survivor | First verified response after confirmed loss | Consecutive reads entirely inside outage | First recovered response after restart request |
| --- | --- | ---: | ---: | ---: |
| A1 | B1 | 238 ms | 35 | 37,943 ms |
| B1 | A2 | 504 ms | 36 | 39,848 ms |

All 192 scheduled GETs succeeded across 191 seconds. The maximum
interval between starts was 1,010 ms. The longest read took 175 ms.
The change in wall versus monotonic elapsed time at sample starts
stayed below 1 ms. A1, B1, A2 and B2 answered 6, 88, 88 and 10 reads
respectively. These counts describe one observation point and a short
window. A one-second cadence cannot exclude shorter interruptions
or establish a detection-time bound or an availability objective.

The outside controller recorded the cut request and waited for the
hypervisor to report the VM absent from its running list. Handoff
uses the first verified GET started after that acknowledgement and
ends when the client finished reading. Recovery includes the operator
request to restart the guest, verified cold boot, private delivery of
the connector credential and selection by the edge. Traffic shifted
automatically. Restart and credential delivery required the operator
harness. This exercise does not establish unattended disaster recovery.

The first recovered guest served before the second cut. Each recovered
guest kept its own engine identity, revision and generation. Boot,
instance, invocation and placement changed. No retired owner responded.
An independent browser loaded the fixture in each single-origin test,
during both outages and after recovery.

## Other observations and failed attempt

- Before publication, guest startup rejected the initial service
  identity configuration and later denied execution under the runtime
  directory. The final fixture uses executable files under the application
  prefix and verifies effective privileges. No route was exposed by
  either failed boot.
- With each guest alone, three challenges passed and six disallowed
  routes returned 404 per guest. One earlier request during connector
  startup received HTTP 530 before the second solo test passed.
- [The interrupted series](interrupted.json) retains all 473 observations.
  The first 141 succeeded. During the second return the observer lost
  connectivity, the credential delivery window expired and both guests
  eventually stopped under their guards. There were 36 transport errors
  and 296 HTTP 530 responses. The longest recorded operation exceeded
  11 seconds. Local monotonic time failed to account for the full
  wall-clock interruption. This trace cannot qualify recovery or
  continuity. The repeat inhibited idle sleep on the observer, added
  a wall-clock cross-check and used new run directories.
- A pre-boot memory guard refused one start before the repeat.
  The retry on A required 5 GiB before boot and stopped below 4 GiB.
  The lowest sampled available memory during the repeat was 4,464 MiB
  on A and 26,108 MiB on B, above the agreed 3 GiB floor.
- Three separate reads with both guests off returned HTTP 502 without
  fixture content or challenge evidence after the repeat. The same
  result was observed between the solo and paired stages.
- The interrupted run recorded withdrawal on local service expiry.
  A local negative control changes the owner and verifies that the reader
  signals withdrawal without returning a body. We did not measure
  public failover for a live but unhealthy application.

## Scope and replay

Both Paçoca guests had one vCPU, 768 MiB RAM and their existing 3 GiB
disks. Each offline fixture had half a CPU, 64 MiB and 32 tasks. The
outbound connector and local Gateway ran inside the same guest as the
site. Only the connector could resolve names or reach the allowed edge
transport. The protected network, disk, media and serial settings were
compared with the original configuration after shutdown. Temporary
media, the proxied record and the dedicated tunnel were removed.
The provider inventory confirmed no active tunnel or record.

| Linux amd64 input | SHA-256 |
| --- | --- |
| Engine | `3b03ecb488f4765ee068a3369922a8bde4e39da1aa0bb10583f7f21d9dbb4ad7` |
| Gateway example | `73ec40b9556bbc2f5e857a08fe805a8049101ea1ec95143db24a11641fd7cedf` |
| cloudflared 2026.12.2 | `758796d8fdea3c095a6899865e50a7a80b99d12d63a6e0e881ac14dcb1da51c2` |

Run `python3 -B audit.py` and `python3 -B -m unittest` here.
The [completed series](measurements.json) and interrupted run use
milliseconds relative to the first scheduled read. Each row gives
sequence, start, end, HTTP status (zero for no response), validation
outcome and placement alias. Events give time, guest and action.
The boot event acknowledges start initiation. Private console evidence
and fresh public reads establish recovery separately. The replay checks
the recorded decisions and timing. It cannot independently authenticate
redacted source logs. See the [operator procedure](README.md) for a
new run.

Shared edge, zone, tunnel policy, upstream connectivity and physical
parent failure remain risks. The test covers one immutable synthetic
site. It provides no evidence for writes, replicated data, fencing,
customer domains or sustained load.
