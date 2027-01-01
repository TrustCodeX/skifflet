# ADR 0088 · Revert the runtime and operating system without reverting data

**Status** Proposed · **Date** 2027-01-01

## Context

[ADR 0087](0087-clean-guest-rebuild.md) restored a logical checkpoint
and eight later transactions to a clean guest. Returning to an earlier
system image could still discard writes acknowledged on a newer build.
An engine installation binds its private state to the running binary.
Reusing that ledger across builds would invalidate the recovery evidence.

## Decision under review

Rehearse a planned handoff with one immutable site. Use two offline
Paçoca Live amd64 guests and the same Debian kernel. Keep two verified
Skifflet builds and two independently identified Paçoca roots. Build the
lab media from pinned OS inputs with enrollment removed. Record the
source verification, media and binary hashes. Require the booted system
to expose the expected OS tools. Hash the actual controller executable
through its running process. A changed label alone cannot pass.

| Stage | Guest | Paçoca | Controller |
| --- | --- | --- | --- |
| Baseline | A | 0.14.0 | Previous |
| OS update | B | 0.15.0 | Previous |
| Engine update | B | 0.15.0 | Candidate |
| Engine rollback | B | 0.15.0 | Previous |
| OS rollback | A | 0.14.0 | Previous |

Change one software component per transition. Provision each stage
with a fresh private engine directory. Reapply the verified immutable
site from local inputs. Preserve its exact image, normalized revision,
content and limits. Never downgrade a ledger in place. Keep both
guest disks intact and write only into new trial directories.

The operator freezes writes, collects acknowledgments independently
of the exported rows and confirms the previous guest is off before
admitting a successor. Carry all 40 synthetic records from ADR 0087.
At every stage compare every receipt, payload and event against the
outside witness before serving. Commit one new synthetic transaction
with its event, reopen the database and recheck the whole history.
Preserve the writes made on the candidate through both rollbacks.
Do not restore an older data snapshot to make rollback succeed.

## Alternatives and consequences

Reverting a VM snapshot couples application state to system age.
An in-place update can hide differences between builds and leave no
verified fallback. A clean deployment costs startup time and requires
an explicit write freeze. On a mismatch stop, keep both guests fenced
and preserve the last complete export for review. No parallel writers,
automatic fallback or shared writable directory are permitted.

## Validation and rejection criteria

One guest may run at a time with 1 vCPU, 768 MiB and its existing
3 GiB disk. Require external supervision and at least 3 GiB available
on the parent. Keep the site offline at 500 millicores, 64 MiB and
32 tasks. No real data, credentials, shared folders, external traffic,
notification delivery or enrollment. Restore original media and leave
both guests off.

Require five distinct boots and installations, no overlapping execution,
verified guest and disk assignments, unchanged application identity,
21 correct timed responses per stage and exact final parity of 45
receipts and events. Measure each interruption separately. Reject
stale data, a skipped stage, reused ownership, an unexpected executable,
any missing acknowledgment or a wrong OS capability. Report interrupted
attempts and any interval above the proposed 15-minute limit.

This experiment uses local lab media and a fixed kernel. It does not
qualify a signed production release channel, kernel upgrades, migration
of live databases, transparent failover or the full
[customer acceptance contract](../../validation/hosted-site/acceptance.md).
