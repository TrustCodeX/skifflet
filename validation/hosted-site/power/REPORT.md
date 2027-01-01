# Guest storage and power loss · preflight only

**2027-01-01 UTC · Paired trial blocked.** No target reached the armed
checkpoint. There was no qualifying fault, cold return or paired result.
The [procedure](README.md) and [ADR 0085](../../../docs/adr/0085-guest-storage-and-power-loss.md)
remain open for review.

| Question | Observed evidence | Disposition |
| --- | --- | --- |
| Distinct backing storage | Both offline guests booted for inventory. Each exposed its own 3 GiB ext4 disk. The operator verified distinct virtual disk IDs and filesystem UUIDs without mounting or formatting them. | Inventory only |
| Assignment and site visibility | On guest A, the operator rejected a wrong guest identifier and a peer disk UUID in the pre-mount predicate. The verified mount used the assigned device. From the site process root the own marker was present, the root was read-only and both operator database and engine ledger paths were absent. | One direction only. No physical disk exchange or cross-guest isolation verdict. |
| Same-boot data | On A, 32 individual SQLite commits to a new operator-only directory retained the same digest and scope throughout the witness window. Engine and deployment identities matched before and after. | No reboot continuity evidence |
| Same-boot site | A returned 181 correct responses in 180.021 seconds. Maximum loopback latency was 1.102 ms. The minimum sampled available parent memory was 5,003 MiB. | Baseline without a paired fault |
| Acknowledged data and incomplete write after hard power loss | No external pre-cut receipt and no recovery boot | Blocked in both directions |
| Engine restart and service readiness | No changed boot with an active deployment | Blocked in both directions |

## Why the paired trial stopped

An initial start was withheld below the parent memory threshold. After
the reserve recovered, one guest failed to start twice. The hypervisor
reported power-off but a residual process held its log files. The operator
could not clear it. No host restart or unrelated workload change was made.

A separate witness preflight first stopped during setup because the
supervisor mistook a printed shell error handler for a failure. Anchoring
the failure markers to the beginning of the line fixed that distinction.
The successful witness run used a new directory. Both guests ended powered
off with their original optical media and disk identities verified.

Six local Python checks passed, including a **process exit** with a pending
transaction, receipt changes, boot reuse, assignment rejection, missing
supervision and review versus readiness. A process exit leaves the OS
and its caches running. These tests cannot establish power-loss durability.

## Inputs and follow-up

The test used the pinned [inputs](README.md#review-the-inputs) and
the following SHA-256 values.

| Artifact | Digest |
| --- | --- |
| Engine | `51d91c5be65bb61b79e96b7d1d6aaf5928c2b15d01006c2656b809196087d536` |
| CLI | `d4838c36c4aa28a56b43bb2a8cbef9b6a12e91de07cfb6af1e52e6dd4e063304` |
| Guest operator | `1cbddc14c14f15c80c3756140503b2f92d4414bc0848dbaa5338ba8939f79db0` |

Before retrying, independently verify that the hypervisor released the
guest and its logs. Use a new run identifier for each direction. Keep
private receipts outside both guests and audit the complete pair.
The [boot observer](../../../crates/engine/src/ledger.rs) moves active
projects to review after a boot change. The
[project controller](../../../crates/engine/src/oci_project.rs) rejects
ordinary changes in that phase. This is a code observation. A real recovery
boot has yet to establish the exact behavior of the serving site.

Storage durability, complete isolation, service recovery and
[paid hosting](../../../docs/qualification/hosted-sites.md) remain blocked.
