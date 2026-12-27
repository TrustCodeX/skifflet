# Stage 4 results · Debian 13 amd64

On 2026-12-27 the [isolation trial](../README.md) passed all
**30 cases across five rounds** on one disposable guest. Each round also
ran a separate numbered neighbor. The [CSV](debian-13-amd64.csv) contains
counter deltas for the 30 cases. Zeros in the first two rows of each
round indicate that the launcher rejected the attempt before creating
a workload. The runtime never received those requests.

| Case | Passed | Failed | Observed in every round | Longest time to collection |
| --- | ---: | ---: | --- | ---: |
| Required PIDs controller unavailable | 5 | 0 | Launcher exit 78, no Instance | 31,110 µs |
| Empty workload leaf removed | 5 | 0 | Launcher exit 78, no Instance | 63,040 µs |
| Denied operations | 5 | 0 | `socket` and `mkdir` returned `EPERM`, exit 0 | 125,232 µs |
| CPU quota | 5 | 0 | 12–35 additional throttled periods, exit 0 | 2,352,608 µs |
| Memory limit | 5 | 0 | One local OOM kill, manager reported `signal/killed/KILL` | 493,689 µs |
| Task limit and forced stop | 5 | 0 | 32 tasks, one denial, `timeout/killed/KILL` | 5,512,029 µs |

The time column starts at entry to the driver's finish step, including
the last live check and stop request where applicable. It ends when
the result exists and both the unit and cgroup are gone. All cases
met the 10 s bound. Setup, journal sync and runtime deletion are
outside that interval. The numbers check a teardown deadline only.

## What distinguished the kills

Both exhaustion cases ended with SIGKILL. In the memory trials the
manager recorded a signal in all five runs. The leaf's
[local memory counters](https://www.kernel.org/doc/html/v6.12/admin-guide/cgroup-v2.html#memory)
showed 19–36 additional `max` events, one `oom` event and one
`oom_kill` per run. The auditor requires all three deltas and the
matching kill to attribute the exit to local pressure.

In the task trials, PID 1 and 31 children filled the leaf. The next
attempt returned `EAGAIN`. The stop observer saw the original init
ignoring SIGTERM. The manager enforced the five-second stop timeout.
Each trial recorded one `pids.events` denial and zero local OOM kills.

All 35 exit records came from the corresponding service's `.control`
including the ten pre-creation failures. The 25 created workloads
ended with `populated 0`. Each cleanup deleted its own runtime state
and the second pass found it absent. The selected setup traces showed
no attempted mutation outside the allowed paths. The 25 deletion traces
showed no cgroup mutation. An independent check found exactly the 35
planned intents for this series.

## Neighbor continuity

The driver observed the same neighbor before and after every case in
each round. Each stream advanced during all six case windows. The
auditor found consecutive messages with matching end markers and no
PID denials, memory pressure or OOM kills in the neighbors.

| Round | Numbered stdout lines | Numbered stderr lines | Neighbor exit |
| ---: | ---: | ---: | ---: |
| 1 | 471 | 471 | 0 |
| 2 | 460 | 460 | 0 |
| 3 | 513 | 513 | 0 |
| 4 | 544 | 544 | 0 |
| 5 | 420 | 420 | 0 |

## Controlled shutdown and reboot

A separate trial verified a running unit immediately before an orderly
guest reboot. After the boot ID changed, the driver checked three
independent records.

| Before shutdown | Observation on the new boot |
| --- | --- |
| Completed `deny` invocation | Its original result digest matched and the evidence passed verification again. |
| Intent persisted before unit submission | Interrupted, no Instance and no exit code. |
| Running neighbor | Caught SIGTERM, recorded `success/exited/0` during shutdown and left an empty leaf. |

The driver retired the old runtime metadata without looking up the old
PID. No invocation was relaunched. Three recovery calls returned the
same outcomes, including one after a fresh smoke round. Replaying the
main audit after reboot produced a byte-identical CSV. The two smoke
rounds, one before and one after reboot, also passed all six cases
and both neighbor checks. These rounds and the reboot trial are excluded
from the main series. A deliberately incorrect manifest had already
been rejected before submission.

Final inspection found a running manager with no failed services, trial
units, residual processes, cgroups, mounts or live runtime directories.
The guest retains private records and the retired metadata for review.

## Environment and inputs

The [stage 1 guest profile](../../stage1/results/README.md#environment-and-reproducibility)
used Debian 13.8 amd64, Linux 6.12.122, systemd 257.13, four vCPUs,
8 GiB RAM, no swap and cgroup v2. Workload networking stayed disabled.
The launcher used Youki `libcontainer` 0.9.0 and the stage 1 lockfile.
The release build used Rust 1.100.0 and Zig 0.14.1 targeting x86-64
Linux with glibc 2.36. The linker ignored a deprecated optimization
setting. The fixture used the static musl target. Tracing used Debian
`strace` 6.13+ds-1 and `libunwind8` 1.8.1-0.1. Build outputs can vary
with the toolchain.

| Artifact | SHA-256 |
| --- | --- |
| Stage 1 lockfile | `61a02d9da1a42071726d0a44b900620e0c0de0a1927d5d01c1a5b71dd851a844` |
| Stage 4 launcher | `a356e13d413fbdfe56fe1d6f4c6f3235d71f5d9ad7fa477d4139974f28364d72` |
| Static fixture | `4e60d7455ff085a87a262d45a8a4d1798144eaad2c2e3dec4e6561f49b85f158` |
| Driver | `0bd47412ff29096a5d2d142c1b1dae2bf3ee980a1c8bcb7ef87a7cb3dab08656` |
| Auditor | `9cadd710dbf4d6e6d84a754d79f463e79a7028ea225ce29a99cd69d124085a67` |
| Ten installed inputs including tracing tools and stage 1 driver and template | `f6eb5af08adf8b1303d296f7fe4d69f37f57e85051cee97da1269a42e08f58af` |
| Published CSV | `5a96022d01d6fcb1c850eb83026e52728dff75f9445f674292bb8127fe1d1ebb` |

## Limits of the result

Controller withdrawal was local to one unit. The missing leaf was
removed **before** the last admission check. A concurrent loss between
that check and library attachment remains untested. The syscall trace
covers selected setup and deletion operations on this build. It provides
no general proof of confinement. Guest-wide exhaustion, abrupt power loss,
untrusted bundles and other host profiles remain untested.

The reboot check uses the standalone driver and private records.
Integration with the stage 3 controller and its database remains open.
The experiment makes no host cost or throughput claim.
