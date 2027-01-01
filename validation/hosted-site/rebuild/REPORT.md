# Clean guest rebuild and logical restore

**2027-01-01 UTC · One planned rebuild passed after a preflight retry.**
The replacement served the original immutable site **180.426 seconds**
after confirmed source shutdown. All 40 synthetic receipts and all
40 corresponding event IDs matched. This is one observation within the
proposed 15-minute budget. Paid hosting remains blocked.

## Timeline

The outside supervisor used one UTC clock. Times include operator work,
the transfer to a separate machine, VM creation, an interrupted first
boot, the retry and guest startup. The source had already exported its
records and stopped the site during teardown. This interval measures
reconstruction from confirmed power-off. It does not measure total
client-visible downtime.

| Seconds after source off | Observation |
| ---: | --- |
| 0.000 | Original guest powered off with the serial transcript retained |
| 65.788 | First boot of a new guest on a new blank disk |
| 86.580 | First boot stopped before formatting or starting the site |
| 153.806 | Same replacement booted again after correcting the operator check |
| 178.922 | Modified backup refused before destination creation |
| 178.925 | Original checkpoint restored and tail verified after reopening SQLite |
| 180.426 | Matching site body and a new live instance verified |
| 200.479 | All 21 subsequent HTTP probes and final receipt comparison passed |
| 203.916 | Replacement powered off |

The first preflight used the offset option instead of the output column
option for the filesystem signature check. The operator corrected the
read-only check, verified the creation receipt and unchanged VM and disk
IDs, and read all 3 GiB as zero before formatting the new disk. The
supervisor observed rejection and parity in the same polling cycle.
Their timestamp difference cannot measure restore throughput.

## Evidence and limits

- The [procedure](README.md) ran on two distinct Paçoca Live guests
  successively on one parent. The original guest stayed off throughout
  reconstruction. Its payload was restored by the operator after an
  escaped-path comparison blocked automatic media cleanup. The original
  assignments were checked before the replacement was created.
- The backup contained 32 records. Eight later commits were replayed
  in order. The original receipt stream was checked independently of
  the restored rows. A changed payload with a valid shape failed the
  receipt check. The replacement did not mount the old disk, clone a VM,
  restore a ledger or inherit boot recovery authority. The source kept
  its previous directories. Both guests ended off with the source media
  restored and the replacement payload detached.
- Guest, filesystem, boot, engine, generation and live instance identities
  differed. Image, revision and site body matched. Each site answered
  21/21 timed probes, retained the same live process over its window
  and had no view of the operator database or ledger at their host paths.
  Both workloads used UID 65532, half a CPU, 64 MiB and 32 tasks.
- Minimum observed free parent memory was 4,704 MiB during source
  operation, 4,874 MiB during the interrupted preflight and 4,735 MiB
  during the retry. Each active guest had 1 vCPU and 768 MiB RAM.
- [Measurements](measurements.json) come from the source and completed
  replacement transcripts. The replacement start field refers to the
  retry. The failed preflight timings above come from the separately
  retained supervisor log. Serial data, assignments, raw receipt IDs,
  archives and absolute times remain private.

This [ADR 0087](../../../docs/adr/0087-clean-guest-rebuild.md) trial used
the [ADR 0086 binaries](../power/RETURN.md) with fresh installations
and the original static controller unit. It exercised a new deployment,
without invoking the old installation's one-shot restart policy. The
guest and audit code came from `14023e33e914e91924858ada78de08370b0ebb93`.
Eight rebuild tests and 18 existing local validation tests passed.

| Artifact | SHA-256 |
| --- | --- |
| Engine | `3b03ecb488f4765ee068a3369922a8bde4e39da1aa0bb10583f7f21d9dbb4ad7` |
| CLI | `d4838c36c4aa28a56b43bb2a8cbef9b6a12e91de07cfb6af1e52e6dd4e063304` |
| Guest trial | `9c8afe4d791a39f201b97cbe24aa9caac5ca87e7aaf7f5e24126a119cc7db809` |

The receipt and backup streams share a producer. The comparison cannot
establish independent client acknowledgment, backup authenticity or
zero loss after an unexpected host failure. No customer data, independent
ingress, real mail, OS upgrade, rollback or automatic failover was tested.
The [joint launch criteria](../acceptance.md) remain open.
