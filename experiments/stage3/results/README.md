# Stage 3 results · Debian 13 amd64

On 2026-12-27 all **200 [short jobs](debian-13-amd64.csv)** recovered
their original exit exactly once in the local SQLite database after the
transient workload unit disappeared. The [experiment](../README.md)
alternated two jobs on one disposable guest. Every trial used fresh
identities and a separate database.

| Observation | Exit 0 | Exit 42 |
| --- | ---: | ---: |
| Controller killed before replying and before OCI release | 100 | 100 |
| Exit file published while SQLite was exclusively locked | 100 | 100 |
| Missing evidence reported as unknown with zero imported results | 100 | 100 |
| Interrupted import rolled back before commit | 100 | 100 |
| Committed result survived loss of the importer | 100 | 100 |
| Cleanup recovered across both sides of runtime deletion | 100 | 100 |
| Retries returned the same receipt and code | 100 | 100 |
| Jobs with both journal markers and no duplicate launch observed | 100 | 100 |

## What the failures showed

The controlling service died after recording creation and handoff. The
independent observer held the final release checkpoint until it had verified
controller death. It kept the controller database locked through workload
exit, publication by `ExecStopPost` and unit collection. A repeated start
request resolved to the original invocation. Both journal markers survived
even for jobs that exited immediately with 42.

After collection the driver temporarily withheld the result file. Every
attempt stayed unknown and retained its runtime state. Once the original
file was back, the driver interrupted four separate controller processes
in each trial, for 800 injected SIGKILLs in recovery alone. Each pre-commit
death left a nonempty rollback journal. Reopening through the controller
showed no uncommitted result. After commit, the same receipt and code
survived all later retries. The cleanup state remained in progress across
both a present and an already removed runtime directory. Recovery completed
without recreating the directory or forcing deletion.

Two separate [conflict trials](conflict.csv) presented a second result with
code 7 after normal recovery. Both retained the first receipt and code,
entered quarantine and stayed blocked after restoration of the genuine
file. Two smoke trials also passed. These four trials are excluded from
the main table. An invalid manifest was rejected before a new intent.

The [auditor](../audit.py) matched each original invocation, Instance,
manager, exit record and receipt. A separate inspection across all 204
attempts found 204 distinct Instance IDs and 204 distinct receipts. Final
inspection found no failed services, trial processes, units, cgroups,
mounts or Youki runtime directories. The guest retains the private evidence.

## Environment and reproducibility

The guest used the [stage 1 host profile](../../stage1/results/README.md#environment-and-reproducibility)
with Debian 13.8 amd64, Linux 6.12.122 and systemd 257.13. Workload network
access stayed disabled. The experiment reused the original static payload,
OCI policy and revised launcher and driver from stage 1. The installed
[stage 2 controller](../../stage2/results/README.md#environment-and-inputs)
only wrote the submitting controller's termination record. The stage 3
binary links the shared host and SQLite code from this checkout.

The release build used Rust 1.100.0, the checked-in lockfile, bundled
SQLite and Zig 0.14.1 targeting x86-64 Linux with glibc 2.36. The linker
ignored a deprecated optimization setting. Other toolchains can produce
different binary hashes.

| Artifact | SHA-256 |
| --- | --- |
| Stage 3 lockfile | `868a462928ff8e763286137debe31e595fd6c41d19c6d32724d6bacfa24f5f2c` |
| Rust controller | `ae1d2891fa4a8fad38485db0b280a43cef25c70002b809616ec80619cd5c3874` |
| Driver | `8b967365275b60b53db79b58ee089c2eb23bd494cddeffe29d4701cc06cedc10` |
| Auditor | `e8adda433660fd7fbaa669b89a32b12ac368a28904f6a34c3baa72a8c386af5b` |
| Eight-file manifest | `797be968529fb3d94da3df603b793c153094d2c443a9c8014853a91bbefab935` |
| Main series | `50ac74c80fc8676439e81b9e72361c20825ff3efb6f03cf2b30bc0e41f509031` |
| Conflicting evidence | `35deea93359de1da68587a6b2e7908c1193359172c836a1d7180279651ce40b4` |

The CSV interval starts just before publishing the final checkpoint and
ends when the driver observes the exit file, unit collection and absent
cgroup. It includes observer and service-manager work. It cannot establish
launch performance or controller recovery latency.

## Limits

Exactly once here means one durable local result for the same reserved
Instance and invocation across retries. The operator supplies the same
private directory and request. The test makes no guarantee about arbitrary
application side effects, client delivery or cross-host coordination.
A single active job at a time keeps the manager inventory unambiguous.

The test covers controller death after a confirmed binding. Losing the
launcher, losing the host, running out of disk space and partial deletion
inside the runtime library remain separate failure cases. The supervisor
and storage stayed available. The missing-file injection models evidence
unavailable to the reader. It does not reproduce an actual disk failure.
No ADR status changed.
