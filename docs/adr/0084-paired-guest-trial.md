# ADR 0084 · Measure one noisy neighbor in two offline guests

**Status** Proposed · **Date** 2027-01-01

## Context

[Hosted site admission](0083-hosted-site-boundary.md) constrains a model.
It has not demonstrated that a second guest remains responsive while
the first reaches its resource limits. Co-residency in this trial tests
contention only. It cannot demonstrate independent failure domains.

## Decision under review

Use two new disposable TrustCode OS Paçoca Live amd64 guests with separate
boot identities, disks, local Skifflet state and pinned synthetic content.
Limit each guest to two vCPUs, 1536 MiB and 4 GiB of writable disk. Keep
at least 3072 MiB available on the parent. Strip enrollment from the
boot path, omit secrets, disable shared directories, clipboard, public
networking and forwarding. A dedicated internal link may carry only
synthetic controls between the guests. Use host-side independent supervision
and timeouts. Stop on reserve breach, loss of monitoring or neighbor failure.
Keep existing guests and host configuration unchanged.

Use a reviewed read-only site and a separately identified diagnostic
image. Both use the same single-service policy, private namespace,
UID 65532, 500 millicores, 64 MiB and 32 tasks. Give each revision a
fresh ledger. Never expose a test action in the serving image. Run only
fixed diagnostics with bounded operands. Verify an authorized positive
control before interpreting a denied synthetic target. Check process and
namespace identity, cgroup settings, site responses and admission denials.
No real data, arbitrary endpoints, privileged workload or customer traffic.

Apply one pressure class at a time. Inspect cgroup counters for CPU,
task and memory limits. Exercise block, inode and I/O limits only on
bounded disposable storage. Distinguish workload, guest and hypervisor
enforcement. Do not grant site storage to exercise a host filesystem.
Probe the other site every second for at least 120 seconds per class.
Require correct content, no request longer than five seconds, no missing
response or replacement. Reverse the guest roles. Record failures,
timing gaps and unavailable evidence. Shut down both guests on completion.

## Limits and rejection

A successful diagnostic is not a production application result. Synthetic
readers cannot establish the absence of all cross-guest access. Guest
limits cannot establish storage pool isolation. Reject a case without
an actual limiting event and independent neighbor observations. A failed
control, unintended connection, changed identity, lost data or host impact
blocks qualification. No placement, recovery, product, release or paid
launch decision follows from this experiment.
