# Cold return of an immutable site

**2027-01-01 UTC · Both sites resumed once in the paired virtual power trial.**
The [manual-review baseline](REPORT.md) recorded zero correct responses
in each direction. With the [opt-in policy](../../../docs/adr/0086-hosted-site-boot-recovery.md)
both engines recovered the original deployment and launched a new site
instance. Paid hosting remains blocked.

| Target | Confirmed rows | Cut to readback | Cut to verified HTTP | Guest startup to readiness | Subsequent HTTP | Neighbor HTTP |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 32/32 | 25.497 s | 26.303 s | 0.992 s | 41/41 | 181/181 |
| B | 32/32 | 28.646 s | 30.369 s | 1.168 s | 41/41 | 181/181 |

The first two times measure the outside observer's interval from the
power-off request through cold boot and polling. The last timing starts
inside the guest just before the installation is mounted and the controller
is started. Only this interval has a 30-second startup budget. HTTP
readiness includes the expected body and verified live ownership. The
target was unavailable during the power cycle. Two samples cannot establish
a recovery objective.

## Evidence

- The supervisor cut power to one guest at a time after saving the
  acknowledgment outside both guests. The same dedicated disk returned
  on a different boot. All 32 committed SQLite records matched the
  original receipt and the pending insert was absent each time.
- The controller reused its engine identity, generation, revision and
  image. The invocation and instance changed. The process had its
  expected read-only root and site marker. Neither the operator database
  nor the engine ledger was visible at its host path inside that root.
  No repeat pull, Compose up, ledger edit or replacement database was used.
- Each replacement kept its identity across 41 successful requests over
  40 seconds. The other site served its own content for 180 seconds
  without changing its process, deployment or receipt. Peak neighbor
  response times were 10.007 and 1.799 ms with A and B as targets respectively.
- Available parent memory stayed above the 3,200 MiB stop threshold at
  all samples. The minima were 4044 and 3907 MiB, with maximum gaps
  of 4.633 and 4.845 seconds. Both guests ended powered off with their original
  media and disk identities verified.

## Scope and reproduction

Follow the [paired procedure](README.md) with a new opted-in installation
per run. Each guest used 1 vCPU, 768 MiB RAM and its own existing 3 GiB
disk. Each site ran offline with half a CPU, 64 MiB and 32 tasks. The
supervisor powered the guest back on and the Live boot hook started the
controller. The engine alone decided whether to resume the site. A second
loss of that replacement requires review. Manual stops, partial launches,
assignment mismatches and retry exhaustion are covered by rejection tests.
The two real cuts exercised eligible sites only.

The [redacted measurements](return-measurements.json) include relative
event times, probe latencies and comparison outcomes. Original serial
records, identifiers and operator receipts remain private. The public
extract cannot authenticate the experiment. The [auditor](audit.py)
passed both directions and still rejected both original baseline runs.
Twelve selected Linux engine tests passed on both guests in each round
before the cut. Eight power tests and four continuity tests passed locally.

The engine and test executable come from `7206d2b930cf2dba3a2f502886f741bb5f8ef869`.
The trial and auditor come from `2541693ebfe3b7ed8aae44cc21345b1c1fafe883`.
The target payload manifests matched across the cut except for the mode
selector. The trial used separate release logs per launch to avoid
the existing log lock described in the baseline.

| Artifact | SHA-256 |
| --- | --- |
| Engine | `3b03ecb488f4765ee068a3369922a8bde4e39da1aa0bb10583f7f21d9dbb4ad7` |
| Engine tests | `8326e50bb2bf6d9f0a0e6067683b4cb28b8cadf9462e964f385797d7a6cdd3a5` |
| CLI | `d4838c36c4aa28a56b43bb2a8cbef9b6a12e91de07cfb6af1e52e6dd4e063304` |
| Guest operator | `aba7fb4f3c157ff3d3bfa6a629f26530625e35c300a8e00286e1db54923650ea` |

The [launch gates](../acceptance.md) still require independent failure
domains, real request durability and a verified restore. This test did
not exercise host power loss, automatic host startup, traffic failover,
customer data, backup recovery or hostile workloads.
