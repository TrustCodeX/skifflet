# ADR 0087 · Rebuild a hosted site and restore independent data on a new guest

**Status** Proposed · **Date** 2027-01-01

## Context

[ADR 0086](0086-hosted-site-boot-recovery.md) retained the original
installation across a virtual power cut. If its disk is unavailable,
the previous ledger, network leases and boot authority cannot establish
ownership on another machine. The [launch contract](../../validation/hosted-site/acceptance.md)
also requires proof that a backup can be read and later commits replayed.

## Decision under review

Separate reviewed, reproducible deployment inputs from operator data.
A trusted operator captures a consistent, versioned logical backup of a
synthetic SQLite fixture while the original immutable site serves. Commit
a receipt and its notification event together. Record later transactions
as an ordered tail. Retain an independent acknowledgment for each commit,
including its scope, payload digest and event identity. Keep the backup,
tail and witness outside the guest and its parent before reconstruction.
Never export the engine ledger, secrets, leases or live process identities.

Fence the source by confirming power-off and excluding its disk. Create
a replacement VM from verified, enrollment-free Paçoca Live media, with
a fresh disk and fresh engine installation. Supply the same verified
binary, configuration, image and revision. Validate the backup and tail
against the separately retained witness. Restore into an empty private
directory, check the checkpoint before replay, then reopen the database
and compare every committed receipt and event. Publish the site only
after these checks. Require new guest, disk, engine and workload identities
and verify correct HTTP content independently of database integrity.

Use one active trial guest at a time with 1 vCPU, 768 MiB and a dedicated
3 GiB disk. Preserve the source disk and previous directories. Format only
the newly created, verified blank replacement disk. Keep at least 3 GiB
free memory on the parent under external supervision. Retain the offline
[static profile](0083-hosted-site-boundary.md) at 500 millicores, 64 MiB
and 32 tasks with no mounts into the workload. No credentials, enrollment,
external network, shared folders or real messages. Restore the original
source medium and leave both guests off.

## Alternatives and consequences

A VM clone carries stale ownership and depends on the original disk.
A backup without replay loses later acknowledgments. Logical restore
requires a reviewed schema and a complete ordered tail. Keep the source
fenced on uncertainty, preserve the evidence and require operator review
before another attempt. Never enable two writers during fallback.

## Validation and rejection criteria

Reject corrupted, incomplete, duplicate, reordered or foreign data before
publication. Exercise a damaged backup on the replacement. Require exact
parity and an unchanged revision and content. Measure from confirmed source
shutdown through VM creation, restore and verified readiness against the
proposed 15-minute budget. Report any missed check and any retries.
Keep the two machines off at completion.

This tests a planned loss of access to a VM. It cannot establish physical
host recovery, distributed fencing, off-site retention, authenticated
backup custody, live order collection, mail delivery, zero loss during
an unplanned fault or readiness for paying customers.
