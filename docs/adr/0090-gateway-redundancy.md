# ADR 0090 · Qualify two independent Gateway processes for one read-only site

**Status** Proposed · **Date** 2027-01-01

## Context

[ADR 0089](0089-two-host-failover.md) showed that a single Gateway can
withdraw and readmit either guest. Its [two-host report](../../validation/hosted-site/failover/REPORT.md)
also records a failed run when the surviving guest lost its memory
reserve. Neither trial covered the loss of the Gateway itself.

## Decision under review

Run one unprivileged Rust Gateway on each physical parent, outside its
Paçoca guest. Both processes use the reviewed static lab build, the
same pinned image and revision, distinct temporary identities and
independent in-memory admission state. Each observes both live guests
through authenticated relays. Keep the existing two-probe admission
policy and reject a stale or mismatched owner. A replacement process
must discover its backends again.

A client on a third machine owns a fixed pair of private endpoints and
one logical site. It alternates GETs across qualified Gateways. Remove a
failed path on transport error, timeout, non-success or invalid content
and retry a read at most once on the other qualified Gateway. Bound each
attempt and the entire read. Recheck a withdrawn path independently.
Require two consecutive valid checks of the expected deployment before
returning it to rotation. Require a real read through each path. Never
serve a cached result, replay a mutation or change the endpoint list in
response to a fault. When no path qualifies, fail explicitly.

The operator owns host placement, host key verification, ephemeral
credentials and process supervision. The fault driver can terminate
one exact trial process and start a replacement. It cannot change
routing, supply health results or redirect traffic. Keep the private
guest channels, loopback listeners and relay credentials separate from
production. Give each Gateway at most half a CPU, 128 MiB and 32 tasks.
Keep both ADR 0089 guests running throughout measurement, with their
existing disks, no formatting and no external guest network. Preserve
the [revised parent memory guards](../../validation/hosted-site/failover/REPORT.md)
and stop the trial on a breach.

## Alternatives and consequences

Two processes on one parent share its failure domain. A single new
forwarding service would move the only ingress dependency. A client
with two configured endpoints can exercise both paths without a public
address change. This requires a participating client. An ordinary
browser still needs a redundant edge. The observer, its relay transport
and the test network remain common dependencies. The two Gateway
processes share neither a lease store nor a leader. Both may serve the
same immutable revision concurrently.

## Validation and rejection criteria

1. Verify distinct parents, executable hashes, resource ceilings, both
   live instances on each Gateway and successful reads through both
   Gateways. Pin the guest boots, engine identities, deployment and live
   owners for the duration of the run.
2. Use one monotonic observer clock. Account for every logical read and
   each attempt including failures during detection. Keep health checks
   separate. Record path, serving guest, latency and process lifecycle.
   Reject an observation gap over three seconds.
3. Abruptly terminate one Gateway after confirming its peer serves.
   Confirm process exit independently. Require withdrawal within five
   seconds of confirmed loss, zero failed logical reads and at least
   30 consecutive survivor reads spanning 30 seconds. The surviving
   Gateway must continue to serve both unchanged guest owners.
4. Start a fresh process on the same endpoint. Require fresh admission
   and reads through both Gateways within 60 seconds of the start
   request. Repeat in the other direction after full recovery.
5. Reject manual routing changes, unknown responders, replaced guests,
   missing transitions, extra retries or incomplete accounting. Test
   invalid responses and total outage separately. Retain private raw
   logs and publish an anonymous replay. Stop the trial processes,
   discard temporary credentials, power off both guests and verify
   original media assignments.

The [customer acceptance contract](../../validation/hosted-site/acceptance.md)
still requires physical parent failure, independent public ingress,
writer fencing and durable transaction evidence. A process outage
alone cannot close these gates.
