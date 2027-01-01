# ADR 0092 · Fence writes through a durable external order journal

**Status** Proposed · **Date** 2027-01-01

## Context

[ADR 0091](0091-public-ingress.md) exercises public reads. A live
responder cannot prove that a previous order survived or that the
previous writer stopped. [ADR 0083](0083-hosted-site-boundary.md)
assigns requests and mail to a separate platform API. Preserve that
boundary. Keep customer code and writable storage out of the static
site. Test a synthetic data service beside the verified site in each
guest, with an independent operator journal on a third machine.

## Decision under review

Use a single trusted sequencer for one run. It owns the only client
write path, a durable ordered log and an increasing writer epoch.
Serialize changes to authority with record assignment. Bind the grant
to the placement and boot. Require its current value at admission
and before releasing a receipt. A guest cannot mint a receipt alone.
Do not use elapsed time, DNS or the service catalog to grant ownership.

Bind every command to a run and authenticated private channel. Allocate
one immutable sequence, request key, payload, receipt and outbox ID in
a local transaction. Durably record the order and outbox event together
on the authorized guest before acknowledging. Mirror the same bytes
to the peer while available. Keep exact retries stable across promotion
and reject conflicting key reuse. Unknown delivery requires reconciliation
by key. An assigned record may survive a lost response. Never reassign
its sequence or allocate a second event.

Each store uses SQLite rollback journaling with
[EXTRA synchronization](https://www.sqlite.org/pragma.html#pragma_synchronous).
Compare the ordered contents including event IDs against the journal.
A returning guest must have an intact local prefix containing its
confirmed work. Refuse divergence, gaps, stale grants and unexpected
installation or revision. Replay missing entries in order before granting
ownership. Persist the new epoch before issuing writes. A disconnected
former writer may hold old data. It cannot authorize a new journal entry
or acknowledge a delayed result. Keep the surviving writer after rejoin.

## Alternatives and consequences

Requiring both guests for every commit would stop writes during a cut.
Two independently writable stores would need a conflict policy and
could issue two notifications. A full consensus group with independent
voters would tolerate more coordinator failures and requires separate
qualification. Here the third machine stores actual data and must be
available for every acknowledgment. Stop writes when the journal or
both guests are unavailable. Preserve the journal for reconciliation.
The lab provides no automatic replacement for a lost sequencer.

## Validation and rejection criteria

- Use two isolated Paçoca guests on separate parents. Each gets one
  vCPU, 768 MiB RAM, a new directory on its existing 3 GiB disk and
  the offline Skifflet static profile. Guard at least 3 GiB of available
  parent memory. Use synthetic orders, local serial channels over SSH
  and no shared folders, guest internet, public route or external mail.
- Start one logical request per second. Record attempts, ambiguous
  responses, retries, writer changes and externally retained receipts.
  Test a lost reply, conflicting payload, obsolete epoch and withheld
  communication. Require fail-closed behavior without the journal.
- Cut the active guest's virtual power and independently confirm it
  stopped. Automatically acknowledge a new order through the survivor
  within 15 seconds and sustain at least 30 distinct acknowledgments
  spanning 30 seconds while alone. Bound each logical request to
  15 seconds. Report missed deadlines and retries separately.
- Verify the previous disk prefix before repair, a new boot and live
  owner, stable engine identity and revision, catch-up and equal exports
  within 180 seconds of restart. Reverse only after full convergence.
  Require an order and one pending event for every confirmed key on
  both guests. Reject loss, duplicate effects, mismatched hashes,
  unverified cuts, hidden observation gaps or two authorized writers.
- Shut down both guests, restore original media and preserve private
  evidence. Publish only anonymized measurements. Keep physical host
  loss, actual customer APIs, public writes, email delivery, backups
  and the [remaining launch gates](../../validation/hosted-site/acceptance.md)
  outside this result. No changes to production or the engine ledger.
