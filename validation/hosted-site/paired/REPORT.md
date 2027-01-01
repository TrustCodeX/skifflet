# Paired guest observations · 2027-01-01 UTC

**Paid hosting remains blocked.** Two disposable guests on one parent
completed the [ADR 0084](../../../docs/adr/0084-paired-guest-trial.md)
engineering trial. The unchanged neighbor answered every scheduled
request in each direction. The [joint qualification](../acceptance.md)
still requires evidence across the OS, placement, edge and product.

## What ran

- Paçoca Live amd64 0.1 lab root, Linux 6.12.117, VirtualBox 7.2.8.
  Verified the source media against the lab copy and compared the Live
  filesystem bytes. The boot path excluded enrollment and masked its
  unit. This older lab root has no independent stable OS qualification.
- One vCPU, 768 MiB RAM, no swap and a distinct 3 GiB virtual disk per
  guest. One internal control link with no default route. No shared
  folders, clipboard, NAT, bridge or parent forwarding. The operator
  checked the expected OS, disk, network, cgroup v2 and absence of
  alternate runtime commands. Only Skifflet ran the sites.
- One service per guest, numeric UID and GID 65532, read-only root,
  no operator environment or secrets, 500 millicores, 64 MiB and 32
  tasks. Each guest used a fresh ledger for each role. A diagnostic
  ran opposite a static site, then both switched roles. No customer
  traffic, public endpoint or live product data.
- The Linux CLI normalization test and six hosted engine unit tests passed
  in each guest. The operator checked the pinned inventory and live catalog,
  process identity and environment, five namespace boundaries, cgroup
  settings, zero effective capabilities, no-new-privileges and seccomp mode.
  The site process received only the engine-owned `PATH=/`.

## Scope of the isolation checks

In each direction the diagnostic read its own label and failed to read
the synthetic guest file, secret marker and memory-backed canary. The
operator verified those paths from the guest. The diagnostic could
neither write the test path nor connect to the local control socket or
the fixed guest and peer TCP controls. Both operator-side listeners were
reachable. The static server returned only its own label and did not
expose the diagnostic check. Each guest served the expected image.

These are bounded negative observations. The absent `/other` fixture
path has no positive foreign-data control. A hidden memory-backed file
does not demonstrate protection against cross-process memory reads.
The parent was never targeted. There is no claim about hypervisor
escape, metadata endpoints, IPv6, DNS, browser or API authorization,
customer records, preview/live separation or independent enforcement of
placement. The guest roles shared a parent and reused their respective
VMs between phases.

## Contention

Each row measures the other site's HTTP response over guest loopback.
Probes run once per second from offset zero through 120, extended through
134 for memory. Every sample required the expected body within five
seconds. After each window the operator rechecked the invocation, PID
and process start time. These are local response times, excluding ingress.

| Pressure | Evidence on each side | B observing A, probes / max ms | A observing B, probes / max ms |
| --- | --- | ---: | ---: |
| Blocks | ENOSPC, 0 blocks and 243 free inodes | 121 / 1.154 | 121 / 0.963 |
| I/O | 120 MiB in 128.071 s (A) and 127.950 s (B) | 121 / 1.142 | 121 / 1.045 |
| Inodes | ENOSPC, 0 inodes and 5,060 free blocks | 121 / 0.953 | 121 / 1.024 |
| Memory | 1 cgroup OOM kill | 135 / 1.814 | 135 / 0.826 |
| Tasks | 32 tasks, 1 denial | 121 / 1.552 | 121 / 1.915 |
| CPU | 1,280 throttling events | 121 / 1.813 | 121 / 1.249 |

All 1,480 requests returned the expected content. Nearest-rank p99 was
0.992 ms and the maximum was 1.915 ms. There were no missed samples
or observed neighbor replacements. The external observer recorded
1,901 physical memory readings over 1,634 seconds. The minimum was
5,107 MiB, above the 3,200 MiB stop threshold. The largest interval
between recorded whole-second timestamps was four seconds at startup.
Both runners reported completion. Both guests were independently verified
powered off afterward.

The memory child held 48 MiB before touching 80 MiB. The observer window
extended past the planned kill. The workload reported SIGKILL and the
kernel recorded a cgroup OOM kill. The trial did not capture a synchronized
timestamp for the kill. Task creation returned EAGAIN at the ceiling.
CPU counts are deltas of `nr_throttled`.

Disk and I/O tests used separate operator-controlled guest writers because
the site cannot mount storage. The 120-second block window included the
end of the fill and time at ENOSPC. It did not measure a full two minutes
after ENOSPC. Each block and inode test used a disposable 24 MiB ext4
filesystem. The bandwidth test reused a 4 MiB direct-I/O file with a
1,000,000 B/s guest cap. Shared pool quotas, IOPS, log growth and image
staging remain unverified.

## Failures and changes before the measured run

- Boot checks needed a masked-unit check, an explicit system bus and an
  executable location outside a noexec runtime directory.
- The original hosted profile rejected supplied environment variables
  but the runtime required a search path even for absolute `/site`.
  The [revised engine](../../../crates/engine/src/hub/site.rs) supplies a
  constant path only after rejecting operator and image values. It
  requires a new candidate review.
- An earlier disk run returned ENOSPC with three blocks still reported
  available. The observer rejected it. The final scratch filesystem used
  4 KiB synchronous writes, no delayed allocation and zero reserved
  clusters on the verified loop device alone. The zero-block check stayed
  in place. All reported measurements come from one subsequent paired boot.

## Reproduction and provenance

Use the [instructions](README.md) and [guest observations](observations.jsonl)
to recompute the aggregates. The public extract contains no boot logs,
parent identifiers, raw control messages or signed placement record.
Replay verifies internal consistency only. Retain original private records
for independent review. Power state and observer coverage require separate
checks.

Engine source `17e9081a7ca461913b5b6a40cf1ca4c87a10a5de`,
crates tree `1359984d80b4468392c4e611289dd2f528fc5a4e`,
runner commit `3c33a8d4c69e14125b4d491bd745d2840d3e81f3`. SHA-256 values follow.

| Artifact | Digest |
| --- | --- |
| Cargo.lock | `7df3de257ba53e03dfdebf6af9e367c27bef4d4ed27fb8d4beb183b066fec8b0` |
| Live filesystem | `59aa17b2efb39f71d9cce6cd99a27f5db832b48432e1e76b141d6c7dc05fa40e` |
| Engine | `51d91c5be65bb61b79e96b7d1d6aaf5928c2b15d01006c2656b809196087d536` |
| Native CLI | `d4838c36c4aa28a56b43bb2a8cbef9b6a12e91de07cfb6af1e52e6dd4e063304` |
| Init | `0d66fb3e42a896b407057f0b357e3bca6182241600a58552416e47fef41ee7d3` |
| Network helper | `ef16c3b8c0588bb09873db851ec0d11b8347edf57be8f027660dbfce89819d03` |
| Guest runner | `2ab776d3fb92c6def40e24e117c4a29d4783ceda4aa161f94937eb161805ac66` |
| A static manifest | `65f78922c04336e460bdcba47ce21b7141b5664d66b5a85e81821cc2dfef466a` |
| A diagnostic manifest | `78d1886b4b68bb03179459be739aff4f936c6bd41fab6f97a23f313268a9f145` |
| B static manifest | `b62eb241570c1771e5cf10b4a5130e3858427d7c79eb6ce4b8f8821037307c48` |
| B diagnostic manifest | `2c075103392064b25e1ec6fee66ccaa50da32e66238bff35b3eef04ce617c686` |

Before any customer launch, require a reviewed stable OS and engine pair,
signed placement across independent failure domains, enforceable parent
storage limits, full isolation and product tests, abrupt loss and restore
exercises and the [observation period](../../../docs/qualification/hosted-sites.md).
