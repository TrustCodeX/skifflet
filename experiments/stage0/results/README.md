# Stage 0 results · Debian 13 amd64

On 2026-12-27 one complete series passed **811 of 811 trials**. The
[observations](debian-13-amd64.csv) preserve submission order within
each round. Up to four services ran concurrently. A separate initial
probe and 11-case smoke run also passed and are excluded from this count.

## What happened

| Case | Trials | Evidence after service collection |
| --- | ---: | --- |
| `probe` | 1 | Gate closed without release. The supervised process exited 125. |
| `exit0` | 101 | Each immediate exit returned 0. |
| `exit42` | 101 | Each immediate exit returned 42. |
| `before` | 101 | The launcher died by SIGKILL before creation. No child was reported. |
| `waiting` | 101 | The launcher died by SIGKILL after creation and before transfer. No fixture markers. |
| `ready` | 101 | Launcher loss after transfer closed the gate. PID 1 recorded the waiting process's exit 125. |
| `after0` | 101 | With launcher termination requested immediately after release, the manager recorded exit 0. |
| `after42` | 101 | The same race preserved exit 42. |
| `stop` | 101 | 19 cancellations returned 124 with no markers. 82 handled stops returned 0 with both markers. |
| `term` | 1 | After launcher exit the process handled SIGTERM and returned 0. |
| `force` | 1 | After launcher exit the process ignored SIGTERM. The manager reported a timeout and SIGKILL. |

The launcher waited on the pidfd in the two immediate-exit cases so it
could not voluntarily return ahead of the fixture. Across all four short
job cases, **404 results matched**, including 202 exits with code 42.
The test distinguishes an unreleased process from a successful run. A
stop racing release can legitimately have either outcome in the table.
The split describes this series only.

The [independent audit](../audit.py) matched 811 distinct manager
invocations to the per-attempt files. There were 710 confirmed creations
and 609 handoffs. At each handoff, the host saw PPID 1, the same process
start time and the same delegated leaf. The manager's main PID changed
from launcher to fixture and notification access became `none`. Each
result writer ran in `.control` outside the workload's limits. No expected
result or stream marker was missing. No trial service, process or workload
cgroup remained after the series. A separate wrong-digest check refused
admission before recording a new attempt.

## Environment and inputs

- One disposable VirtualBox 7.2.8 guest, 4 vCPUs, 8 GiB RAM and 40 GiB
  dynamic disk, ext4, no swap. No other engine was installed. The physical
  host was shared. This run did not measure resource efficiency.
- Debian 13.8 amd64 generic image, updated before the trial. Linux
  `6.12.122+deb13-amd64`, systemd `257.13-1~deb13u1` as PID 1, Python 3.13.5,
  unified cgroup v2 with CPU, memory and PID controllers. Journald used
  distribution defaults with a persistent journal directory.
- Rust 1.100.0, `x86_64-unknown-linux-musl`, `rust-lld`, locked libc
  0.2.191 and the release profile. See the [procedure](../README.md)
  for the complete fixture, limits and commands. The executable includes
  the root filesystem setup, seccomp filter and fixture logic.

| Input or output | Digest |
| --- | --- |
| Debian generic amd64 raw image before customization, SHA-512 | `c7cb2190d19945ccc8f2d7ac4714298ac30cc34ed09e73b3aa3b8caa51ea96079c05c4ef52aa183855d93cc186bfc28905c0ed2354d895d805ca542bc15fc904` |
| Executable, SHA-256 | `fde7454f6cd5a9aa9ee3c4fac83b16b2d5ce040fb62479493e1a3510d14f273d` |
| Driver, SHA-256 | `c4e99cf4bd0b82b0f3ab3cd1401fe0616e27c029cec7f29492cfbd601e7383cb` |
| Audit, SHA-256 | `ab12322d5168750b0c2c5a356f7bdc078c1014d8ea50eff475cb6396a3b5c318` |
| Sanitized observations, SHA-256 | `501ae9c3981d6df4ee47ec4897f4a816512c47ed61955dc27b3bcc78cbee5be2` |

## Interpretation

The [stage 0 criterion](../../../docs/adr/0007-evaluation.md#advance-one-question-at-a-time)
held on this guest. The Linux process was already PID 1's child before
the notification. The notification changed which process the manager
tracked. No resident per-workload helper was needed after transfer.

The fixture runs fixed code in the sibling process. There is no separate
application exec, runtime intermediate process or controller here. The
observer gates deliberately affect scheduling. This series cannot prove
correctness for every interleaving, general workload safety, log continuity
through controller loss, power-failure durability or cost savings.
[Stage 1](../../../docs/adr/0011-process-ownership-and-lifecycle.md)
would need to establish the same evidence with an actual OCI bundle and
the library's own process tree. It has not run.
