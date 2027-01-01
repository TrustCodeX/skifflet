# Hosted sites · qualification candidate 1

**BLOCKED for paying customers.** This inventory is pinned to baseline
`5226477d2cca3ce20206124676c0462bb4843803` on 2026-12-31 UTC.
Use `git show 5226477:<path> | nl -ba` for the references below.
The proposed [boundary](../adr/0083-hosted-site-boundary.md) needs maintainer review.

| Finding | Evidence | Severity and disposition |
| --- | --- | --- |
| Tenant isolation is unproven | docs/adr/0006-isolation.md:7–11, docs/adr/0055-concurrent-compose-projects.md:95–97, crates/engine/src/oci_project.rs:628–648 | Critical. A grant and a two-project capacity check do not separate customers. Require one VM per isolated site and independent cross-boundary tests. |
| Disk exhaustion remains possible | crates/engine/src/volume.rs:230–234,285–292 and docs/adr/0057-container-storage.md:88–91 | Critical. Count and free-space checks cannot limit subsequent writes. Deny site storage and bound every guest disk, log and shared storage pool. |
| Decisions remain open | docs/adr/README.md:9–89, docs/adr/0001-record-decisions-first.md:18–32 | High. 80 proposals in 81 records. Resolve relevant tradeoffs before paid use. |
| Fast evolution | Cargo.toml:7 and gateway/Cargo.toml:6 | 206 reachable commits in five UTC days. Velocity alone does not establish defects. Freeze the independent components and test the exact artifacts. |
| Release gates exist for earlier scopes | docs/adr/0024-alpha-release-criteria.md:17–27 | High. Developer qualification explicitly excludes production. Require the gates below. |
| OS qualification is incomplete | packaging/deb/PACOCA.md:5–21 and docs/adr/0032-pacoca-live-provisioning.md:32–38 | Critical. An alpha on Live media with manual activation does not qualify this candidate. OS release history and enforcement are external questions. |
| Recovery evidence is narrower | validation/v0310/README.md:45–50, docs/adr/0058-project-reconciliation.md:110–113, validation/v0200/README.md:124–130 | Critical. Orderly reboot, migration on copies and engine metadata do not prove abrupt recovery or business data durability. |
| Product path is absent | docs/adr/0081-independent-rust-gateway.md:16–22 | Critical. Private synthetic HTTP cannot demonstrate domains, requests or notification. Inventory and placement of existing external services are unverified here. |

Reproduce the historical counts at the frozen baseline.

```sh
git rev-list --count --since=2026-12-27T00:00:00Z --until=2027-01-01T00:00:00Z 5226477
git grep -h '^\*\*Status' 5226477 -- 'docs/adr/0*.md' | awk '{print $2}' | sort | uniq -c
```

## Scope freeze

The internal candidate **hosted-site-1** consists of the Linux amd64
0.38.0-dev.1 engine and native CLI at the baseline plus only the reviewed
hosted-site admission change. The Gateway 0.39.0-dev.1 is an independent
private pilot. Exclude it from public ingress qualification. No tag or
release is created. Pin the final Git tree, lockfile, binary, OS image,
policy, site manifest and resolved project SHA-256 values in a signed
qualification record before running any integration test. No floating main.
An absent record blocks trials. Freeze features, admit reviewed blocker
fixes only, then start a fresh candidate and observation period on any
change. Exclude shared guests, arbitrary builds, remote administration,
interactive execution, other runtimes, writable site state, mutable tags,
customer DNS automation in the engine and general Compose compatibility.

## Decision recommendations

These apply to launch scope only. Only the maintainer can accept or reject
an ADR. Prior experiments keep their status. The [index](../adr/README.md)
contains the full proposals and historical scope.

| Recommendation | ADR numbers | Reason |
| --- | --- | --- |
| Keep accepted | 0001 | Record experiments and decisions separately. |
| Accept for the stated scope | 0003, 0004, 0005, 0006, 0010, 0011, 0012, 0013, 0014 | Constrain launch, supervision, ownership and observation. Retain the explicit limits of the isolation claim. |
| Accept for the stated scope | 0020, 0021, 0022, 0023, 0033, 0034 | Local control, deadlines, idempotency and scoped identity evidence. |
| Accept for the stated scope | 0028, 0029, 0045, 0048, 0049, 0050, 0054, 0056, 0079 | Pin execution inputs, restrict networking and observe admitted services. Exclude optional outbound grants. |
| Accept as launch requirements pending tests | 0058, 0083 | Reconcile ownership and isolate serving revisions. Require real recovery and boundary evidence even after acceptance. |
| Reject as launch baselines | 0024, 0031, 0032, 0055, 0057, 0077, 0078, 0080, 0081 | Developer media, shared controllers, unbounded writes and synthetic private pilots cannot qualify customer hosting. Preserve the original experiments. |
| Defer | 0002, 0007–0009, 0015–0019, 0025–0027, 0030, 0035–0044, 0046–0047, 0051–0053, 0059–0076 | Earlier fixtures, compatibility, broader storage, desktop, general discovery and operator conveniences are outside the frozen path. |

0082 was still pending outside the baseline. Defer its private listener
handoff as independent work. No open design has been silently accepted.

## Subsequent lab evidence

[ADR 0084](../adr/0084-paired-guest-trial.md) proposes an offline
engineering trial. The [paired report](../../validation/hosted-site/paired/REPORT.md)
identifies a blocker in the original executor path and pins the revised
binary used in two disposable guests. Keep this separate from the frozen
baseline. Defer acceptance of the trial as production evidence. Nominate
a new reviewed candidate and restart observation after any fix.

## Required launch gates

All of the following remain blocked. Require a reviewer, artifact identity,
raw private evidence, reproduction instructions and measured result for
each. A missing measurement, an unresolved critical or high finding, an
untested restore or a change of build blocks sign-off.

1. Verify signed installation on a clean pinned Paçoca guest, Skifflet as
   sole engine, persistent private state, automatic startup and enforced
   placement across two independent failure domains.
2. Demonstrate zero cross-scope access and bounded effects of resource
   exhaustion with simultaneous controls. Include browser and API boundaries.
3. Prove the complete publish, order, notification, rollback and restore
   path with synthetic data and failure injection.
4. Verify hard power loss, upgrade, rollback and clean reconstruction.
   Proposed targets are zero lost acknowledged orders and recovery within
   15 minutes per exercise, subject to product approval.
5. Observe the same candidate for 14 consecutive days after the last fix.
   Require one synthetic end-to-end order per minute, at least 99.9% recorded
   within 5 seconds, zero missing or duplicate committed orders and no
   unexplained monitoring gaps. Verify alert delivery, on-call ownership,
   containment, customer export, deletion and incident handling. Require
   explicit maintainer sign-off before any paid traffic.

The thresholds are proposals. No availability commitment follows from them.

[Integration owners, trial procedures and receipt checks](../../validation/hosted-site/acceptance.md)
