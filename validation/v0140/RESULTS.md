# PostgreSQL guest report

**Passed** on a disposable Debian 13 amd64 VM. The [project](compose.yaml)
ran PostgreSQL 16.16 Alpine and psql from the same official Linux amd64
manifest. The controller used private DNS, one isolated network, no
external route and no published port. No package or release changed.

## Observed transactions

The [client](billing.sql) inserted 100 units on every start and read the
committed balance back from PostgreSQL. The server wrote a separate CSV
on the export volume. The harness verified both values at each step.

| Event | SQL total | Export | Lines in /work/history | Client restarts |
| --- | ---: | --- | ---: | ---: |
| Initial up | 100 | 1,100 | 1 | 0 |
| First client replacement | 200 | 2,200 | 2 | 1 |
| Second client replacement | 300 | 3,300 | 3 | 2 |
| Down followed by fresh up | 400 | 4,400 | 1 | 0 |

The provider invocation stayed unchanged during both retries. The
client received new invocation IDs and retained the same working file
inode. Replaying the initial request did not add another transaction.
Down removed the private directory. A new generation used a different
working directory and recovered both persistent volume IDs.

The attempted write under /input failed with a read-only filesystem error.
The source inode and contents remained unchanged. The live mount options
included noexec, nodev and nosuid. An application write to either named
volume did not modify any regular file in the image store.

## Admission and collection

- Ten direct API requests with invalid mount paths, overlapping targets,
  shared ownership, writable or auto-created input, root identity or
  an unapproved entrypoint failed before provisioning.
- Swapping the existing volume targets was rejected. Removal failed
  during use, with stale IDs and while data remained after down.
- The final trial preserved the synthetic datasets privately and removed
  only the two empty objects by expected ID. Both generations reached
  down. Four operation receipts completed. Six invocations were collected,
  including two injected kills and four normal exits. Both PostgreSQL
  shutdowns returned zero.
- The final ledger passed its integrity check. No invocation root, work
  directory, runtime entry, active volume, image, service, timer, guest
  listener or trial mount remained in the final deployment. The network
  snapshot and firewall digest matched their original values. Earlier
  pilots were kept inactive outside this deployment.

## Limits and verification

| Service | CPU | Memory | Tasks | UID and GID |
| --- | ---: | ---: | ---: | ---: |
| db | 1 | 256 MiB | 64 | 70 |
| billing | 0.5 | 96 MiB | 16 | 70 |

The [harness](trial.py) inspected cgroup controls and processes, empty
effective capabilities, no new privileges, seccomp filtering and distinct
private IPC namespaces. It also checked isolation from the guest mount,
PID and network namespaces.

The manifest digest was
`sha256:a21b89cba8b1d2fde2c32d6bf5b50d540ab370ac05e93dfc63ad36a8893341ae`.
The build host verified ten layers, 119,000,345 compressed bytes and
309,708,288 expanded archive bytes. The guest independently pulled and
verified the digest during a single timed HTTPS window for UID 65531 with
a 120-second expiry and 2 GiB service limit. It used the [import-only
policy](import.json) during the initial pilot. Subsequent builds reused
the verified store offline with fresh ledgers and the [execution
policy](hub.json). The reproduction instructions use one fixed policy
for both phases with execution gated by offline mode.

The final build passed 74 Rust tests on Linux, including 11 alpha regression
tests. The build host passed 21 Python tests, Rust formatting, Clippy with
warnings denied, the catalog build check and Ruff.

## Findings and limits

- The initial initdb run needed signal file descriptors. A read-only
  remount of /dev also applied nodev, blocking /dev/null. The approved
  IPC profile now uses a private root-owned tmpfs with directory mode
  0555 and permits signal file descriptors. Alpine emitted a warning
  about missing system locales. The trial explicitly used the C locale.
- Read-only bundles initially retained hard links after collection.
  The final controller collects the entire invocation root after verified
  termination while preserving generation-owned work across retries.
- The experiment exercised client failure and orderly database recreation.
  Database crash recovery, production authentication, concurrent volume
  writers and full Docker writable-layer semantics remain outside this trial.

## Final binaries

| Binary | SHA-256 |
| --- | --- |
| skifflet | `e58b121321b3a6b9d996746cb19f259df1c09b09f2e2c4436cb744478c120cd3` |
| skifflet-engine | `318e18bf42b7df80ddd49bec360697d731621ac116206366907fea1264e69cbc` |
| skifflet-init | `11e4ccf75b458e891101d3ed9ccd89e5ad61fdb3013c56eb89926806a97d61e2` |
| skifflet-net | `ef16c3b8c0588bb09873db851ec0d11b8347edf57be8f027660dbfce89819d03` |
