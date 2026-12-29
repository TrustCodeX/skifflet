# Stateful OCI Compose guest report

**Result** Passed on a disposable Debian 13 amd64 guest with cgroup v2.
Linux 0.13.0-dev.1 is a development build. No package or release changed.

## Application observations

The [trial](trial.py) ran one [project](compose.yaml) over three generations.
The Python service held a single SQLite file on the exclusive named volume.
The Node.js API wrote an exclusive startup marker under /work and reached
the database service by its DNS name. The client used guest loopback.

| Check | Observation |
| --- | --- |
| Admission | Fourteen malformed or unauthorized direct requests rejected. Existing listener retained on collision. No provisional volume or attempt. |
| Startup | The provider was running with a negative probe while the API was held with no start record. It became healthy and the API served a balance of 0. |
| Live failure | After committing 100, the provider returned HTTP 503 to the probe. Health changed to unhealthy, then back to healthy on recovery. Both invocation IDs stayed unchanged. |
| First and second API failures | Each replacement served 100 on the original port, with a new invocation, fresh /work and the same provider. Replaying up retained the restart counter. |
| Third failure | The budget stayed at two, the project failed and the port closed. A fresh up was refused until down. |
| Persistence | A second generation read 100 and committed another 100. A third read 200 from the same volume ID after another down and up. |
| Teardown | Replayed requests did not resurrect the project. Active and mismatched-ID removals were denied. SQLite integrity returned ok with two rows totalling 200. Explicit removal by matching ID succeeded. |

The final ledger contained eight collected attempts, three completed up
receipts, three completed down receipts and no pending operations. The
three injected API failures were the only abnormal exits. The other five
main processes returned zero. All three generations reached down.
The final deployment had no registered volumes, images, workload cgroups,
runtime entries, writable roots, guest listener or residual mounts.
The guest network snapshot and firewall digest matched their baselines.

## Isolation and provenance

- Python ran with 96 MiB, 0.25 CPU and 16 tasks including its supervisor.
  Node.js ran with 192 MiB, 0.75 CPU and 48 tasks. The trial checked
  cgroup values, namespace separation, UID/GID 65532, empty effective
  capabilities, seccomp and no new privileges. Neither service had a
  default route. Only the API published guest 127.0.0.1:18080.
- The importer verified four layers per pinned image. Node.js used
  61,542,661 compressed bytes and Python used 16,975,414. Only the
  importer UID received temporary HTTPS access to selected registry
  destinations with an 80-second expiry and a 2 GiB service limit.
  Firewall restoration preceded workload execution.
- Import occurred during the first pilot. Subsequent builds reused
  the verified image store offline with new engine state and separate
  ledgers. The final run compared every regular file hash in the image
  store before and after the workload. It then retired both images.
  Earlier pilot data remains outside the final deployment.
- The Linux guest passed 71 Rust tests including 11 alpha regression
  tests. The build host passed 21 Python importer and network tests,
  Rust formatting, Clippy with warnings denied and the catalog build check.

## Findings from the pilots

1. The CLI normalizes a short named mount with an empty volume options
   object. Direct API validation now accepts both equivalent shapes.
2. Opening and writing a file-backed database required additional path
   metadata and positional write support. The application storage
   profile permits lstat, pwritev and pwritev2.
3. Flushing each copied file blocked startup long enough to exceed the
   project deadline. Disposable copies now skip those individual flushes.
   Bundle verification, ledger durability and the startup deadline remain.
4. A replacement could report running before serving an HTTP request
   through the reused IP. Assigning stable link addresses on the isolated
   bridge and its endpoints allowed both replacements to serve requests
   within the trial window. The probe also drains a bounded response
   before closing to avoid resetting the server during body writes.

These checks cover a specific SQLite workload and a live provider with
two API replacements. They do not cover crash recovery of a hot journal,
replacement of the database itself, controller loss during a replacement,
host reboot or Docker Compose conformance.

## Tested artifacts

| Binary | SHA-256 |
| --- | --- |
| skifflet | `b348db6f0b62d58db886288f0e1a281227e2dc714fa0a1e680fc77bae2f08529` |
| skifflet-engine | `ff6e2b7203eb1b25ad3f8ec95c5e33574125564b0081fe72531e3b162bde8b80` |
| skifflet-init | `fd0b77fa4a244b62a979201c4ef489ff91b701ee06ffe2300ce025be98f28284` |
| skifflet-net | `ef16c3b8c0588bb09873db851ec0d11b8347edf57be8f027660dbfce89819d03` |
