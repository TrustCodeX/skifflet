# Stage 9 results · Local engine recovery

On 2026-12-28 the [integrated Rust engine](../README.md) completed one
controlled series on a disposable Debian 13 amd64 guest with four virtual
CPUs, 8 GiB of memory, Linux 6.12, systemd 257, unified cgroup v2 and no
swap. The same executable served the CLI, controller, launcher and helpers.
Three static payloads provided the reviewed jobs, counters and limit tests.
No container daemon or catalog service participated.

**24 attempts produced 21 confirmed OCI Instances.** Three launchers failed
before creation. The ledger retained one terminal observation per attempt
and 61 distinct mutation receipts. The controller verified runtime removal
for 23 attempts. One deliberately conflicting record blocked cleanup and
replacement. No workload unit, startup timer or controller remained active
after the final phase.

## What the driver observed

| Test | Observation |
| --- | --- |
| Protocol | An unprivileged client could not connect. Five malformed, unsupported or oversized frames and an unknown profile were rejected. |
| Admission | A kill before commit left no receipt. A kill after commit left one. Retrying each request produced exactly one exit-42 job. |
| Import and removal | Killing the controller during result import and again after runtime removal preserved exit 42 and converged on completed cleanup. |
| Storage | An exclusive database lock and SQLite page exhaustion both refused admission without recording a receipt. A stopped replica published its result while a separate exclusive lock was held. |
| Startup | Explicit cancellation and expiry with the controller absent both prevented release. The waiting init needed bounded forced teardown. Neither case ran the payload. |
| Limits | A missing leaf and withdrawn PIDs controller each caused exit 78. A killed launcher also produced no Instance. The remaining cases observed denied operations, CPU throttling, a local OOM kill and task exhaustion at 32. The neighbor stayed available to the supervisor. |
| Replicas | Concurrent identical requests returned the same receipt. Both replicas kept manager ID, PID, process start time and Instance after controller loss. A new attempt changed the replaced replica's identity. An old retry and delayed stop left the replacement running. |
| Conflicting evidence | The driver substituted a status of 42 after an exit of 0 had been committed. The controller retained 0, quarantined the attempt and refused replacement. The driver restored the original file and preserved the conflicting copy. |
| Reboot | With the controller offline, a live replica stopped during a normal guest reboot. Its exit was recovered. A second attempt with deliberately withheld evidence remained interrupted with unknown status and blocked replacement until its original record returned. An earlier exit 42 remained queryable. |

## Output continuity

Each row includes the two original replicas and one replacement. The driver
checked both numbered journal streams from 1 through their matching final
markers, including the controller outage. It also interrupted a client wait.

| Snapshot client | Numbered stdout lines | Numbered stderr lines | Gaps |
| --- | ---: | ---: | ---: |
| Absent | 293 | 293 | 0 |
| One unread local snapshot | 316 | 316 | 0 |

The counts reflect different run durations. The unread `ps` reply could
fit in a socket buffer. This does not establish behavior under sustained
backpressure or a stalled catalog exporter. A later stage must test the
versioned reader independently.

## Evidence and limits

The [driver](../trial.py) checked live transitions. The separate
[audit](../audit.py) read the stopped SQLite database, receipts, fixture
digests, independent records, guard outcomes, resource counters and saved
stream sequences. Two reads produced byte-identical [public counts](series.csv).
The reader can check consistency of recorded evidence. It cannot reconstruct
every transient observation or authenticate a compromised root operator.

The quota case forced `SQLITE_FULL` on a disposable write using the same
connection. It did not exhaust the filesystem, lose exit media or simulate
a power cut. The reboot used orderly shutdown. Polling, root-only access,
bounded journal pages and an instrumented fault driver limit the scope.
The series provides functional evidence for the fixed profile. It provides
no performance comparison, release qualification, general-purpose image
support or Docker Compose compatibility.
