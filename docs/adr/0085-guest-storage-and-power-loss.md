# ADR 0085 · Verify guest storage and observe recovery across a hard power cut

**Status** Proposed · **Date** 2027-01-01

## Context

[ADR 0084](0084-paired-guest-trial.md) measured contention with one
synthetic site per guest. A responsive neighbor does not prove that a
confirmed write survives power loss. [ADR 0058](0058-project-reconciliation.md)
requires conservative treatment of a changed boot. An intact ledger and
a listening controller cannot establish that the site is available.

## Decision under review

Repeat the paired offline experiment with the same reviewed static site
profile, one vCPU, 768 MiB and a distinct existing 3 GiB disk per guest.
Use one new private directory per independent trial. Never format a disk,
modify an earlier trial, grant a site a mount, enable enrollment or attach
external networking. Retain at least 3 GiB of available physical memory
on the parent with an independent stop guard. Keep the sites at 500
millicores, 64 MiB and 32 tasks. Use synthetic data only.

The operator binds each guest to one virtual disk, filesystem UUID and
role before controller startup. Check the guest, device and mount and
exercise rejection with the peer identity before opening state. Check for
foreign markers and scope mismatches. Refuse missing, ambiguous or changed
state on return. Preserve the original engine identity, project generation,
image and private ledger. Keep an independent witness outside the guest
for committed operator records. Retain a transaction in progress.

Cut virtual power to exactly one identified guest after observing its
acknowledgments and the neighboring site's readiness. Verify power-off.
Cold boot the same guest with the same disk and reviewed inputs. Require
a different boot identity, database integrity, consistent confirmed data
and no partial transaction. Check engine readiness, inventory, project
phase and the actual served content independently. Probe the untouched
neighbor every second for at least 120 seconds through the fault and
verify its original identity. Stop on loss of the neighbor or guard.
Shut both guests down. Reverse direction in a separate trial with new
directories so that neither result depends on repairing the other.

## Alternatives and rejection

Never modify a prior ledger or use a fresh installation to report recovery.
Preserve a review hold and report service recovery as blocked if the
controller cannot safely resume. No automatic retry policy is introduced.
A second image pull, a new deployment, missing evidence, a failed control,
loss of acknowledged data or an unverified route cannot pass the respective
gate. A failed startup remains a result even if the storage checks pass.

This experiment measures a guest power cut on one parent. It cannot
qualify physical storage durability, parent quotas, independent failure
domains, signed placement, business transactions, backup restore or
paid use. Product data remains outside the serving workload under
[ADR 0083](0083-hosted-site-boundary.md).
