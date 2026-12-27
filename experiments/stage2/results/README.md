# Stage 2 results · Debian 13 amd64

On 2026-12-27 we tested controller loss after the OCI application was
already executing. The [procedure](../README.md) uses one disposable VM,
one replica at a time, a separate systemd unit for the controller and
the same Youki `libcontainer` 0.9.0 launcher as stage 1.

## What survived controller loss

All **100 [revised trials](debian-13-amd64.csv)** passed, with one graceful
controller stop and one forced controller death per trial. Fifty trials
started with each fault. The additional normal stop of the third controller
was teardown. Each series had a separate passing smoke trial excluded from
the figures below.

| Measurement | Revised series |
| --- | ---: |
| Distinct workload invocations and Instance bindings | 100 |
| Distinct controller invocations | 300 |
| Recoveries after normal stop | 100 / 100 |
| Recoveries after SIGKILL | 100 / 100 |
| Unexpected workload replacements | 0 |
| Numbered stdout lines | 12,272 |
| Numbered stderr lines | 12,272 |
| Missing, duplicate or reordered sequence numbers | 0 |
| Workloads that handled the final stop and exited 0 | 100 / 100 |

Each recovered controller opened the same SQLite state and observed the
same Service, workload, invocation and Instance. The host observer retained
a pidfd for the original init across both losses and checked the start
time, manager invocation, unit, cgroup and executable. Automatic restarts
were disabled. Each controller generation committed its own observation.
The [auditor](../audit.py) checked both streams in journal order through
the final count, with 99 to 157 numbered records per stream per trial.

A separate check of the private evidence counted 7 to 28 journal records
per stream inside each measured controller-free interval. These intervals
lasted 162 to 356 ms, rounded to the nearest millisecond. They start after
unit collection and end before requesting a new controller. They exclude
startup time and are shorter than the full outage. These are deliberate
short interruptions. Longer outages and journal pressure remain untested.

After the series the guest reported no failed services, trial units,
fixture or controller processes, workload cgroups, trial mounts or remaining
Youki runtime directories. Private evidence was retained on the guest.

## Why the first series stopped

The [first series](interrupted.csv) stopped at trial 76. The first 75
trials matched every expectation. In trial 76 the first controller died
by SIGKILL as requested. The second received a normal stop request, logged
`manager query failed` and exited 1. The third recovered the original
binding. The workload kept the same identity, wrote 128 numbered lines on
each stream and exited 0 during teardown. This still failed the test.
The interrupted CSV records the exit of the controller receiving the
normal stop within the two fault injections. The other 24 planned trials
never started.

The original controller unit used the default stop policy. The Rust
controller periodically calls `systemctl show`. Stopping all processes
in the unit can interrupt a child query before the controller reaps it.
The journal establishes the query failure during shutdown. It does not
establish which signal, if any, reached the child.

The revised [driver](../run.py) sets `KillMode=mixed` on the controller
unit and checks both the effective kill mode and restart policy. This
allows the controller to finish a query during graceful shutdown. The
manager still owns forced teardown after five seconds. Both series used
the same workload unit policy, binaries, auditor and expected results.

## Environment and inputs

The [stage 1 guest](../../stage1/results/README.md#environment-and-reproducibility)
ran Debian 13.8 amd64, Linux 6.12.122, systemd 257.13 and unified cgroup v2.
Outbound traffic stayed restricted. The controller used Rust 1.100.0,
`rusqlite` 0.32.1 with bundled SQLite 3.46.0 and `zbus` 5.19.0.
The build targeted `x86_64-unknown-linux-gnu` with Zig 0.14.1 as C compiler
and linker targeting glibc 2.36. The linker ignored a deprecated optimization
setting. The static fixture used `x86_64-unknown-linux-musl` and `rust-lld`.
Toolchain changes may affect digests.

| Artifact | SHA-256 |
| --- | --- |
| Controller lockfile | `1699c8ed0c61f187217f11f9ee876af4b51e9f10bc2272ee4daf9b44b2da9c3d` |
| Rust controller | `43cdc7cdf0bda785a09c8c6d6bf8cf6025920a788a51584dba2032f875c6c7b6` |
| Numbered fixture | `9675ed63f530541893b6d98c4f7a76d579c86e8d651c9e69c3567503c6c8436d` |
| Initial driver | `a15858e2ed8e9853ea7d3d93f14cc9b03b1ee6261eaa95ac6d0da847d24a5268` |
| Revised driver | `98406b936872f73df1ac8785503f911c87b0300f5608e802587655972f1040cb` |
| Auditor | `b092cd672309983800001093a41d5bf2f33ee372a2aab1d4487615f6b0c5d9b2` |
| Initial manifest | `9f1a84508e4d413bf98d48f63b80138a9553779e6a9cdcae3d72a3a8c7e6ff50` |
| Revised manifest | `a776412cc7beba8767d2d20aa60d00e98ec3ab71135dd143ba5778d5d68bec98` |
| Interrupted series | `0f305108c8e6b346db769bc39d7642c6567c66faf76e2a28361034cf34ce0526` |
| Revised series | `7a008c2a23efe46e53ef55b5a5ef5e26c67992c6a17389d55086d444a29694ec` |

Both manifests also cover the [revised stage 1 launcher, driver and shared template](../../stage1/results/README.md#environment-and-reproducibility).
The preflight rejected a wrong manifest before creating an attempt.

## Limits

The [controller](../src/main.rs) reopens one existing database for one
known replica. The observer supplies the original working directory, holds
its own pidfd and coordinates launch checkpoints. The workload uses journal
descriptors supplied by systemd. No process forwards its output.
This experiment does not cover discovering multiple replicas after boot,
an interrupted SQLite transaction, journal loss, or a workload exiting
during controller downtime. Importing an exit result after controller
loss belongs to stage 3. The startup questions in [ADR 0011](../../../docs/adr/0011-process-ownership-and-lifecycle.md#outcome)
remain open. No architecture status changed.
