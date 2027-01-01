# Offline update and rollback results

**2027-01-01 UTC · Five planned boots completed.** The previous engine
on the previous OS served the same site after rollback. All 40 initial
receipts and five additional commits matched their payloads and event
IDs. The write made on the candidate engine survived both reversions.
The [customer launch gates](../acceptance.md) remain blocked.

| Step | Guest | Paçoca | Engine | Rows in → out | Matching events | HTTP | Off to ready |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: |
| Baseline | A | 0.14.0 | Previous | 40 → 41 | 41 | 21/21 | — |
| OS update | B | 0.15.0 | Previous | 41 → 42 | 42 | 21/21 | 22.675 s |
| Engine update | B | 0.15.0 | Candidate | 42 → 43 | 43 | 21/21 | 22.107 s |
| Engine rollback | B | 0.15.0 | Previous | 43 → 44 | 44 | 21/21 | 21.980 s |
| OS rollback | A | 0.14.0 | Previous | 44 → 45 | 45 | 21/21 | 22.795 s |

The supervisor measured from confirmed power-off to its observation of
the next guest's correct HTTP body, live owner and receipt parity. Each
interval includes media changes and boot. It excludes the previous
guest's drain and shutdown. The site was unavailable during these
handoffs. No concurrent writer or traffic failover was exercised.

## What changed and what stayed fixed

- Two Paçoca Live amd64 guests used distinct existing 3 GiB disks. Each
  had 1 vCPU and 768 MiB of RAM. Only one trial guest ran at a time.
  The minimum sampled available memory on the parent was 3829 MiB.
  Both guests ended powered off with their original media and disk
  assignments verified.
- Each system booted the same Debian 13.8 base, kernel
  `6.12.117+deb13-amd64` and initrd. The lab built separate read-only
  SquashFS layers using the pinned Paçoca root configuration, system
  tools, units and package sources. Before deployment the guest verified
  the installed tool hashes and queried `tc-node capabilities`.
  `tc-recover` was absent on 0.14.0 and reported no armed or configured
  policy on 0.15.0. Enrollment and unattended recovery were disabled.
- The guest hashed the running systemd controller executable twice per
  boot. Only the middle boot used the candidate. All five boots used
  the same CLI, controller unit, private-network helper, local OCI
  image and normalized site revision. Each deployment had a new
  engine identity, generation and live instance. Each served the same
  body throughout its 21 timed checks over 20 seconds.
- The operator reconstructed a new SQLite fixture from the latest
  verified export at each stage. Each new transaction wrote an order
  and outbox event atomically. The audit matched every earlier row
  and event after reopening the database. The final rollback used
  the 44-row export and retained the original installations on disk.
  No engine opened an older installation's ledger.

## Provenance and limits

See the [procedure](README.md), [measurements](measurements.json) and
[ADR 0088](../../../docs/adr/0088-offline-rollback.md). The operator
used fixture commit `6df6cc35a9f85020e2a22d6eabcf800f61c860ba`.
The two engine hashes correspond to the
[previous](../power/REPORT.md) and [candidate](../power/RETURN.md)
builds. The OS inputs came from verified signed source revisions.
The resulting boot media were local lab builds. The hashes below
identify the exact artifacts used.

| Input | Identifier |
| --- | --- |
| Paçoca 0.14.0 source | `f7030edf2e2b9e3b1431ea9be3e31cdd4fa8ef47` |
| Paçoca 0.15.0 source | `1d416a79502a56a76aa965e06fbe577528bdb284` |
| 0.14.0 lab ISO SHA-256 | `2ddf74bfc6783a48be6ef25aac558e2a1193bfd9e58b35da07a1d3bb3431e2d9` |
| 0.15.0 lab ISO SHA-256 | `7cf99334f5bfbc1df91bc59ef3ca5deb623001f0476ce9ea0362241b289893bf` |

The host and a separate machine reproduced the same audit result.
The original [rebuild](../rebuild/REPORT.md) exports, per-stage serial
logs, machine identities and transaction data remain private. Six new
local rejection tests and 26 neighboring tests passed.

This trial covers a planned redeployment of a static application and
synthetic operator data. It cannot establish a signed release or APT
upgrade path, a kernel change, continuous service, live ledger migration,
a real order or email workflow, unexpected host loss, or the proposed
14-day observation period.
