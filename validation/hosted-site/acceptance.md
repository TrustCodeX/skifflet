# Hosted site integration contract

**All joint launch gates remain blocked.** The [local checks](README.md)
exercise admission data. The [two-guest report](paired/REPORT.md) covers
a subset of cases 2 and 3 on an experimental build. The [virtual power
trial](power/RETURN.md), [clean rebuild](rebuild/REPORT.md) and
[planned rollback](rollback/REPORT.md) cover
limited parts of cases 5 and 6 with synthetic records. These tests cannot
qualify the OS, placement, product or recovery stack. This document
authorizes no operations.

## Candidate and ownership

The proposed [candidate](../../docs/qualification/hosted-sites.md) uses
source commit `efeb79745e23e60fbb36db907dd76a30ecccfabe`, crates tree
`566992ad930b610025c80b9a4f8ef2740f6f3458` and root Cargo.lock SHA-256
`7df3de257ba53e03dfdebf6af9e367c27bef4d4ed27fb8d4beb183b066fec8b0`.
Pin the final reviewed tree and built hashes independently. A new tree or
changed inputs require a new qualification. The OS owner must nominate an
immutable stable Paçoca build before the joint trial. Do not substitute the lab build for this candidate.

| Producer | Required evidence | Consumer rejection condition |
| --- | --- | --- |
| Placement and hypervisor | Signed assignment of tenant, project, environment, revision, replica, guest ID, parent failure domain, storage IDs, identity expiry, CPU, RAM, task, byte, inode, IOPS and throughput budgets | Shared guest, reused writable storage, stale identity, insufficient reserve or unknown limits |
| OS provisioner | Signed media, kernel, package list, unit and binary hashes, clock and mount checks, boot ID, cgroup and network observations, fresh ledger identity | Other engine or adapter present, missing mount, overlay fallback, untrusted clock or start requiring manual intervention |
| Skifflet operator | Verified policy and manifest digest, normalized project hash, engine identity, current invocation, numeric credentials, root flags, capabilities, ports and catalog age | Wrong assignment, mutable input, stale catalog, missing service or unauthorized process |
| Platform edge | Domain ownership, TLS identity, tenant binding, route lease, independent readiness, traffic history and failover timestamps | Unknown domain, revoked lease, expired cert, cross-scope route, unreachable replica or sole failure domain |
| Product data and mail | Independent signed client receipts, scoped exports, transaction and outbox IDs, provider events, restore point, backup integrity, elapsed time and audit log | Missing write, duplicate notification, inconsistent scope, unknown delivery presented as success or failed restore |

Every attestation must bind the same trial, candidate and assignment, carry
a timestamp and an authorized signer and be verified outside the guest.
Never place signing keys, production records, private topology or raw
receipts in this repository. Missing signals block routing. Withdraw a
stale lease before reusing a domain or address.

## Joint runbook for a separately authorized lab

Use disposable infrastructure isolated from internal services. Repeat each
case in both directions with two synthetic customers A and B, each with
one project in live and preview. Use equal service names, distinct canaries,
separate preview inboxes and short-lived identities. Use no real credentials.
Retain control measurements before, during and after each fault.

1. **Provisioning and placement.** Start from clean media and pre-staged,
   verified inputs. Record the five evidence sets. Check installed packages,
   units, processes and sockets for only the selected engine. Verify
   automatic startup and externally observed readiness. Repeat with a bad
   signature, missing state disk, duplicate assignment and expired lease.
   Each must fail closed without a second ledger or published route.
2. **Isolation.** From each test identity, exercise approved canary readers
   for its own and foreign files, process memory, secret references, object
   keys, API records, exports, queues and cache. Include host and guest
   management sockets, internal network, metadata, DNS, IPv4 and IPv6.
   Use fixed synthetic targets only. Verify target availability from an
   authorized control and correlate rejection with enforcement logs. Exercise
   wrong domain, reused connection and preview cookies against live data.
   Require successful controls, zero foreign bytes, accepted connections
   or writes and no host control access. An absent reader or unreachable
   control is inconclusive. A diagnostic image requires separate approval
   and cannot stand in for the reviewed service.
3. **Contention.** With independent cleanup and management reserves, apply
   one bounded CPU, memory, PID, block, inode or I/O pressure case at a time
   to A, including logs and image staging. Record actual ceiling counters,
   throttling or rejection and guest plus parent free space. Require B to
   answer one synthetic request per second for 120 seconds per case without
   a timeout over five seconds, errors, restart or missing data. Require
   continued control access and cleanup. Never exhaust a shared host disk.
4. **Publish and notify.** Validate domain ownership and HTTPS. Publish v1,
   place an order, publish v2 and place another per scope. Retry each key.
   Withhold the mail provider during one commit. Require one durable order
   and one owner-notification event per key in the same transaction, a
   protocol before mail recovery and no unscoped read. Recover the provider,
   check a controlled mailbox, correlate delivery and deduplicate callbacks.
   Record separate evidence for visitor confirmation. Prove rollback to v1
   changes served content while preserving v2 orders.
5. **Power and failover.** After the final acknowledgment, cut power to one
   disposable lab host without a shutdown hook. Observe independent ingress
   moving traffic to a healthy replica and verify acknowledgments during
   failover. Record changed boot ID, automatic engine and site recovery,
   fencing and absence of duplicate writers or route drift. Repeat on the
   other side after full recovery. A clean reboot or relay pause is insufficient.
6. **Update and recover.** Stage signed updates on a fresh canary guest.
   Require the same checks before promotion. Revert to a verified previous
   guest, then rebuild from clean media without the old system disk. Never
   downgrade a live ledger in place. Restore independent backups and replay
   committed changes into an isolated copy with mail delivery disabled.
   Compare requests and event IDs after every step. Require zero acknowledged
   orders lost and measure time from fault to verified readiness and receipt
   parity against the proposed 15-minute limit. Repeat with a corrupt copy
   and require rejection. Observe the frozen candidate for 14 days, reset
   after changes and require explicit review before promotion.

## Receipt comparison

Run the comparator on a fixed cohort of acknowledged orders. Freeze the
cohort before the first export. Use another cohort for new orders during
failover and independently reconcile every acknowledgment after the fault.
Use one random 32-character lowercase hex run identifier. Capture
`ack.csv` outside the failing system from the trusted client and transaction
witness. Export the same cohort independently via each scoped data path
at each checkpoint. Use the authenticated reader's scope, never a row's
self-reported owner. Keep repeated rows. Combine the four scoped exports
into one file per checkpoint, with a single header.

```text
run,scope,revision,receipt,payload_sha256,event
```

Use a-live, b-live, a-preview and b-preview with both originating revisions
v1 and v2 per scope. Use globally unique lowercase hex IDs of 32 characters
for receipt and owner event. Hash the same canonical synthetic order bytes
with SHA-256 at capture and on re-read. Use lowercase hex. Maximum 10,000
records per file. Supply published.csv, rollback.csv, power-loss.csv,
upgrade.csv, downgrade.csv, rebuilt.csv and restored.csv alongside ack.csv.

```sh
python3 -B -m unittest discover -s validation/hosted-site
python3 -I validation/hosted-site/continuity.py "$PRIVATE_EXPORT_DIRECTORY" "$RUN_ID"
```

Missing, corrupted, duplicate, changed or mis-scoped rows fail comparison.
Matching files establish consistency only. The tool cannot authenticate an
export, prove completeness of the independent witness or establish that a
fault occurred. Review those separately. Four negative and positive
comparator tests passed locally using generated rows. No customer gate passed.

## Required changes to the product plan

State the sole OS and runtime, candidate freeze and upgrade policy,
static-only scope, separate build and management planes, per-revision VM
cost, dedicated customer failure domains, redundant public edge, verified
domains, API ownership, transactional notification and retry behavior.
Include retention, data residency, export and deletion, capacity limits,
incident contacts, restore objectives, evidence owners and the explicit
paid launch veto. Treat any existing prototype as separate. Inventory
its dependencies before any independently authorized migration.
