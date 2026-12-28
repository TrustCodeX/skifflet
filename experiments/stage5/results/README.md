# Stage 5 results · One Debian guest, two supervision stacks

On 2026-12-28, five paired rounds passed on the **1-vCPU, 8 GiB** profile.
Across all five pairs with 100 sleeping containers, Skifflet used **759–792
MiB less additional guest memory** than Docker Engine. The median paired
difference was **768 MiB**, or **91.7%** using the median of the five
within-pair reductions. The percentage applies to the increase over a clean boot. The
whole guest still used a median of 440 MiB with Skifflet and 1,209 MiB
with Docker.

The [trial](../README.md) supports continuing to evaluate the systemd
handoff for many small idle services. Repeat it on a stable multicore
host with comparable controllers and active workloads before sizing
a deployment or making a general performance claim.

## Evidence

Ten distinct boots supplied 50 windows and 1,110 complete workload
lifecycles, 555 per profile. Each side had 20 controller restarts,
including five with no workload. Every active job survived the restart
with the original process. Both application records were present for
every job. All 1,110 jobs exited successfully and released their resources.
The Skifflet ledger contained 555 bindings and matching imported results
across its five boots. No final-series check failed. Earlier failures
are listed below.

The order was Skifflet first in rounds 1, 3 and 5 and Docker first in
rounds 2 and 4. Both engines started from a fresh restore per round.
The windows within each boot were ordered clean, idle, 1, 10, 100.
Page caches and journal growth accumulated within a boot. No cache
flushes or image pulls ran between densities. The 60-second windows
took 60.000–60.001 s rounded to milliseconds. Sampler process CPU time
ranged from 5.2 to 93.2 ms per window, including inventory and memory
collection. This excludes its subprocesses. The SSH management path and
the observing driver were present on both sides.

### Whole-guest memory and CPU

Memory is the increase in `MemTotal - MemAvailable` above the clean
window in that boot, in MiB. CPU is the guest's busy fraction of one
vCPU during the steady-state window. Each entry is the median with the
minimum and maximum in parentheses across five runs.

| Live jobs | Skifflet MiB | Docker MiB | Skifflet CPU | Docker CPU |
| ---: | ---: | ---: | ---: | ---: |
| Idle | 4.3 (2.3–9.5) | 53.6 (45.2–62.0) | 0.51% (0.50–0.51) | 0.45% (0.41–0.55) |
| 1 | 12.7 (11.4–16.4) | 83.5 (75.6–89.1) | 0.53% (0.46–0.66) | 0.68% (0.63–0.77) |
| 10 | 18.8 (17.4–21.1) | 159.1 (156.6–163.1) | 0.55% (0.51–0.64) | 1.51% (1.35–1.55) |
| 100 | 69.6 (67.1–73.7) | 834.7 (833.0–860.2) | 0.57% (0.53–0.64) | 11.23% (10.88–11.42) |

At 100 jobs the additional memory per job above the **idle engine**
was 0.64 MiB (0.64–0.67) for Skifflet and 7.84 MiB (7.78–7.98) for
Docker. This average depends on density. At 10 jobs the corresponding
values were 1.50 and 10.66 MiB. The idle CPU comparison is inconclusive.
The loaded CPU figures include the entire guest. The trial did not
attribute CPU time to particular processes.

### What stayed resident at 100 jobs

| Process role | Skifflet count | Docker count | Skifflet PSS, MiB | Docker PSS, MiB |
| --- | ---: | ---: | ---: | ---: |
| Controller or daemon | 1 | 1 | 13.08 | 116.36 |
| Runtime service | 0 | 1 | 0 | 62.07 |
| Shim | 0 | 100 | 0 | 595.13 |
| Application | 100 | 100 | 4.32 | 4.31 |
| System manager | 1 | 1 | 6.96 | 7.35 |
| Journal | 1 | 1 | 9.71 | 8.65 |

The counts held at both ends of each steady-state window. The table
shows median proportional set size per role. No Skifflet launcher or
runc process remained at either endpoint. The Docker shims accounted
for a large share of resident memory. Their PSS alone cannot establish
how much memory removing a shim would save. The profiles also differed
in controllers, storage and runtime services. Journal PSS was higher
on Skifflet. Never add host memory, cgroup charges and PSS together.

### Lifecycle timing

All values are milliseconds. Ready and release are medians of the five
within-run medians. Recovery has one observation per engine window.
The [paired summary](summary.csv) includes minimum, median and maximum
for every engine, metric and paired difference.

| Live jobs | Skifflet ready | Docker ready | Skifflet release | Docker release | Skifflet recovery | Docker recovery |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Idle | — | — | — | — | 75.2 | 175.6 |
| 1 | 119.7 | 276.4 | 80.8 | 76.6 | 68.5 | 178.0 |
| 10 | 95.7 | 184.2 | 62.3 | 86.2 | 83.3 | 230.9 |
| 100 | 96.2 | 197.3 | 71.7 | 92.2 | 227.0 | 665.0 |

Requests were serial. The 100-job readiness column measures the typical
start while filling the guest. It does not measure 100 simultaneous
requests. At one job, the release ranges overlapped and the paired
difference changed sign. Recovery measures different control operations,
a local ledger reconciliation and a daemon restart with live restore.
Application continuity was checked independently in both cases.

## Failed pilots and interrupted series

- Using the exact Skifflet startup filter for runc blocked the exec FIFO
  and then descriptor enumeration. A subsequent run rejected Docker's
  repeated primary group. The [reference exceptions](../../../docs/adr/0007-evaluation.md#reference-profile-for-docker-2615)
  keep a fixed trusted payload, reject any distinct group and close the
  additional syscall paths before readiness.
- The initial 4-vCPU series stopped at admission 88 of its first
  100-job window. The adapter checked the executable immediately after
  launcher exit. The live process subsequently matched the application.
  There were 99 requests, 98 durable bindings and 99 pairs of journal
  messages including the previous densities. The operator verified and
  stopped all 88 active jobs, checked their exit records and completed
  non-forced cleanup. No missing binding was backfilled. A bounded
  pidfd-backed exec check and full-density pilots preceded the new series.
- The 4-vCPU Docker pilots encountered guest-wide stalls of roughly 85,
  52 and 68 seconds. A separate run without a connected SSH client also
  lost guest heartbeats. Two vCPUs still produced simultaneous soft
  lockups. The timeouts and the interrupted state were kept outside
  the final dataset. The cause is unresolved. Nothing in these observations
  assigns the pauses to Docker. Both full-density pilots passed on one
  vCPU with no timing alerts. The five pairs began again from scratch.

## Reproduce and inspect

The [guest profile](../../stage0/results/README.md#environment-and-inputs)
used Debian 13.8 amd64, kernel 6.12.122, systemd 257.13, unified cgroup
v2, no swap and 40 GiB of ext4 storage. VirtualBox 7.2.8 used its Windows
hypervisor backend. Other host activity was not controlled. The approved
clone used 8 GiB of RAM. The only profile included in this report ran
with **one vCPU**. Do not extrapolate to a multicore machine.

The [original launcher](../../stage1/results/README.md#environment-and-reproducibility)
uses Youki 0.9.0. The bounded controller uses Python 3.13.5 and SQLite
3.46.1. The reference uses Debian Docker Engine 26.1.5+dfsg1,
containerd 1.7.24, runc 1.1.15 and libseccomp 2.6.0. Rust 1.100.0 built
the static musl application. The [input manifest](trial.sha256) has SHA-256
`1ae41e518700b67cc16353fda5b8682b0513b8fd209381b472bbc4d5425da2c1`.
See [the method](../README.md) for isolation and timing boundaries.

- [Series](series.jsonl) contains all 50 observations, including the
  individual request latencies and the actual timing intervals.
- [Window metrics](windows.csv) retains one row per non-clean window.
  Each engine's clean and idle baselines come from its own boot.
- [Observer costs](observer.csv) contains the 50 sampler CPU durations.

From `experiments/stage5`, run the following offline checks.

```sh
python3 -B -m unittest discover
python3 -B analysis.py --samples results/series.jsonl | cmp - results/summary.csv
python3 -B metrics.py results/series.jsonl | cmp - results/windows.csv
```

Use paired differences computed **before** aggregation. The median
of those differences need not equal the difference between two medians.
Five repeats show the spread on this setup. They do not establish a
population confidence interval.
