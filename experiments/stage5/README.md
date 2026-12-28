# Stage 5 · Compare the cost of two supervision stacks

This [host trial](../../docs/adr/0007-evaluation.md#stage-5--measure-the-whole-host)
pairs Skifflet with Docker Engine on the same x86-64 VM configuration.
It measures a fixed, sleeping process on one host. The service catalog,
networking between workloads and remote reporting stay outside the test.

See the [measurements, interrupted attempts and limitations](results/README.md).

## What runs

- The [Skifflet controller](controller.py) is a single Python process in
  a transient systemd unit. It serializes requests over two root-only
  FIFOs. It persists local Service, workload and invocation identities
  and binds an Instance after observing execution. SQLite uses foreign
  keys, a rollback journal and `synchronous=EXTRA`. A replacement reads
  the existing ledger and reconciles manager invocations, PIDs, start
  times, cgroups and application executables. It cannot replay a start.
  This bounded adapter has no background reconciliation loop. It differs
  from the single-workload Rust controller in stage 2.
- The [stage 1 launcher](../stage1/README.md) still creates the real OCI
  init with Youki, hands ownership to systemd and exits. The controller
  performs both pre-release checks. It imports each independent result
  from the unit's control subgroup and requests non-forced cleanup.
- The [reference adapter](reference.py) runs Docker Engine with separate
  containerd, runc and one shim per workload. It uses the local Docker
  HTTP API on a root-only Unix socket, the systemd cgroup driver,
  overlay2, journald and [live restore](https://docs.docker.com/engine/daemon/live-restore/).
  Docker's bridge, forwarding, masquerading, iptables changes and userland
  proxy are disabled. The daemon and containerd units are transient.
- The [driver](trial.py) runs separately. It checks process inventory,
  private namespaces, credentials, descriptors, capabilities, filters,
  mounts, memory and CPU limits, task count and membership. It holds a
  pidfd per job through recovery, checks the same execution afterwards
  and requires a successful exit and released resources. It verifies that
  the guest firewall and input digests are unchanged at the end.

The identical [static application](fixture.rs) runs as PID 1 with UID and
GID 65532, no network interface other than possible loopback, no terminal,
a read-only root, 8 MiB of private scratch, no capabilities and no new
privileges. The workload gets half a CPU, 64 MiB and 32 tasks. It verifies
socket denial, seals runtime-only syscalls, installs a SIGTERM handler,
writes one fixed-width record to each stream and sleeps. A missed stop
causes a nonzero exit after at most five minutes of polling. Each record
carries the same monotonic timestamp. Journal delivery order can differ.

See the [reference exceptions](../../docs/adr/0007-evaluation.md#reference-profile-for-docker-2615).
Docker repeats the primary GID, sets `HOSTNAME`, supplies its usual managed
mounts and uses more syscalls during setup. Skifflet hard-links the fixture
into a prepared root and uses a limited parent unit and workload leaf.
Both profiles use the same guest kernel and enforce the same measured
workload limits. Their storage, journal metadata and control paths differ.

## Reproduce on an approved lab guest

Use the [disposable guest profile](../../docs/adr/0010-host-compatibility.md)
and [safety review](../../docs/adr/0006-isolation.md). Obtain approval for
the trial, including the reference profile and 100-instance ceiling.
Never run the privileged driver on the operator's workstation. Keep the
original VM and its evidence intact. Use an independent clone with a
private SSH path, a distinct network identity, no host mounts, no agent
forwarding, no secrets and a default-deny firewall. Verify these externally,
including the guest identity before each power or snapshot operation.

1. Build the [revised stage 1 launcher and driver](https://github.com/TrustCodeX/skifflet/tree/fd5d32fe82f4e5b9ee963f9e9a49a8fa600de494/experiments/stage1)
   with the locked dependencies. Pin the original driver from that commit
   even if another experiment has since extended it. Compare against
   [the stage 1 hashes](../stage1/results/README.md#environment-and-reproducibility).
2. Build the application and check the offline tests from this directory.
   Only the guest consumes the resulting executable.

```sh
mkdir -p target
rustc --edition=2021 -C linker=rust-lld -C opt-level=s -C panic=abort -C strip=symbols \
  --target x86_64-unknown-linux-musl fixture.rs -o target/fixture
python3 -B -m unittest discover
python3 -B analysis.py > target/plan.csv
```

3. Verify the Debian packages against signed repository metadata outside
   the guest. Stage the amd64 `docker.io`, `docker-cli`, `containerd`, `runc`
   and `tini` package files. As root on the clone, use
   `dpkg-deb -x PACKAGE /opt/s5/docker` for each. Check dependencies,
   versions, swap, disk headroom, journal configuration and CPU allocation.
   Freeze updates for this offline experiment. Set journald persistent
   storage, 256 MiB system and 64 MiB runtime budgets, one day retention
   and no syslog forwarding. Keep both stacks stopped. Power down the
   clone and take a baseline snapshot.
4. Restore that snapshot for each pilot and trial. Wait for the manager
   to finish booting. Use root-owned directories `/opt/skifflet-stage1`
   and `/opt/s5` with mode 0755, and `/var/lib/skifflet-stage1` and
   `/var/lib/s5` with mode 0700. Use the same local filesystem. Install
   `skifflet-stage1`, `run.py`, `config.template.json` and this stage's
   `fixture` in the former stage 1 installation path, with mode 0555.
   Store their sorted relative SHA-256 listing there as `sha256sums`.
   Copy only `analysis.py`, `common.py`, `controller.py`, `reference.py`,
   `sampling.py` and `trial.py` to `/opt/s5`, mode 0555. To reproduce the
   exact measured file bytes, the staged copy of `reference.py` had an
   extra trailing blank line. Use `(cat reference.py && echo) > target/reference.py`
   before transfer and compare with [the recorded manifest](results/trial.sha256).
5. From `/opt/s5`, independently compare all artifacts with an approved
   manifest before execution. Use the following order with a C locale.
   The manifest digest must come from the reviewed inputs.

```sh
sha256sum *.py /opt/skifflet-stage1/* docker/usr/bin/docker docker/usr/bin/runc \
  docker/usr/bin/containerd docker/usr/bin/containerd-shim-runc-v2 \
  docker/usr/sbin/dockerd /etc/systemd/journald.conf.d/99-s5.conf > trial.sha256
chmod 0444 trial.sha256
sha256sum -c trial.sha256
sha256sum trial.sha256
sudo systemd-run --quiet --unit s5-benchmark --collect --wait --pipe \
  --working-directory=/opt/s5 -p RuntimeMaxSec=1050 \
  /usr/bin/python3 -I -B trial.py "${INDEX:?}" "${MANIFEST:?}" --cpus "${CPUS:?}" --pilot
```

Choose the [approved CPU profile](../../docs/adr/0007-evaluation.md#host-timing-and-alternate-vm-profiles)
with `CPUS` set to 4, 2 or 1. Set the same allocation after restoring
the snapshot, while the clone is off. The reported profile uses 1.
Check both pilots at indexes 0 and 1. Each exercises the clean guest,
idle engine and 1, 10 and 100 jobs. Pilots emit no benchmark rows. Verify
cleanup and preserve private evidence before the next restore. Run the
same command without `--pilot` for each index from 0 through 9. A failed
check stops the trial. Preserve failed attempts separately, inspect
the guest and revisit its profile before restarting. Never fill a
missing row with pilot or synthetic data.

## Schedule and timing

The plan has five paired rounds. Each engine takes a separate
clean restore of the same [Debian amd64 guest](../../docs/adr/0010-host-compatibility.md).
The first engine alternates by round. Within each restore the schedule
includes the clean guest, idle engine and 1, 10 and 100 live instances.
This gives 50 one-minute CPU windows. Image preparation, launch, recovery,
stop and cleanup run outside the steady-state windows.

Before sampling, verify headroom and freeze the guest image, versions,
cache policy, CPU allocation, cgroup and journal budgets. Use the same
fixture executable, output volume, resource limits, non-interactive
terminal policy and network isolation. Keep the Docker daemon, containerd,
runc and shims in the Docker profile. Account for local identity tracking
on the Skifflet side. Record mismatches, storage drivers and observer
overhead. Preserve the previous trials before any guest restore.
Never substitute a Mac compatibility run for a missing reference run.

## Sampling one steady-state window

The [read-only sampler](sampling.py) takes an inventory callback from the
trial driver. The callback must independently identify all managed PIDs
by role at both ends of a window. It must include systemd and the journal.
The sampler compares roles, PID start times and unified cgroup membership.
A changed inventory, unusable PSS, overlapping cgroup roots or a CPU
counter regression invalidates the window.

Read the first eight aggregate [CPU counters](https://man7.org/linux/man-pages/man5/proc_stat.5.html)
before and after a monotonic 60-second sleep. User, nice, system, IRQ and
soft IRQ count as busy. Idle, I/O wait and steal contribute only to the
denominator. Guest time is already included in user and nice. Read
[smaps_rollup](https://docs.kernel.org/filesystems/proc.html) and host
memory after the timed interval. Count each managed cgroup's
[memory.current](https://docs.kernel.org/admin-guide/cgroup-v2.html)
once per window. Record the sampler process's CPU time separately.

The sampler returns gauges and elapsed time without setting `verified`.
The driver adds that flag after checking continuity, isolation, lifecycle
results and cleanup. Matching endpoints alone cannot detect every transient change.
The offline tests use temporary files and a simulated clock.

## Input and interpretation

`python3 -B analysis.py --samples target/observations.jsonl` takes one
validated object per schedule row in order. Pass the same `--rounds`
value to generate and analyze a longer plan. The input schema adds
these fields to the schedule columns.

- `verified` confirms that independent evidence passed identity, isolation,
  lifecycle, continuity and cleanup checks. Missing or failed trials must
  stay visible in the run log. The analyzer refuses an incomplete series.
- `elapsed_us` records the actual monotonic interval. `cpu_busy_ppm` is
  busy time in parts per million of total guest CPU time, normalized for
  all vCPUs. Record scheduling jitter and inspect the elapsed range.
- `host_used_kib` measures total memory minus available memory.
  `engine_cgroup_kib` and `workload_cgroup_kib` represent controller and
  workload cgroups. Each role in `ROLES` has a process count and summed
  PSS in KiB. Keep these overlapping memory views separate.
- `ready_us` and `release_us` each contain one duration per workload,
  from request to first application readiness event and from stop request
  to resource release respectively. `recovery_us` measures one controller
  recovery per engine window and is null on a clean guest.

For each gauge the fixed cost is idle minus clean within the same restore.
The average additional cost at density N is (loaded minus idle) divided
by N. Each run contributes a single median for each latency to give rounds
equal weight. Pair Skifflet minus Docker within rounds before reporting
sample count, minimum, median and maximum. Keep negative deltas. Treat
differences within run-to-run variation as inconclusive.

## Timing boundaries and audit

Prepare the application image or bundle before timing. The first operation
in a loaded window submits one start request for each prepared workload,
serially. The controller persists Skifflet intent inside the interval.
Docker creates and starts the container through two local requests.
Readiness is the first application timestamp in both journal streams,
taken after signal setup. Reading the journal later adds no query time to
this latency. Launch and stop samples include guest scheduling, durable
bookkeeping and the adapter-specific request path.

Wait five seconds after validating the active set. Sample for 60 seconds,
restart **only** the controller, and check continued execution using the
original pidfds. Recovery spans the restart request until Skifflet returns
the reconciled bindings or Docker reports the expected running IDs after
its information endpoint responds. Independent per-process verification
follows the timed interval on both paths. These answers differ in depth.
The shutdown measurement starts at the individual stop request and ends
after result checking and removal of the runtime state on Skifflet, or
after stop, exit inspection, object deletion and cgroup release on Docker.
Separate checks require a closed pidfd target and absence of its cgroup.
A failed job rejects the guest. No application readiness, stop or recovery
times enter the clean window.

Retain the following per index `N` in a private directory before shutdown.
Replace the variable in filenames with the numeric index. Keep aborted attempts under separate
names outside the guest sequence. The [auditor](audit.py) expects the
following files.

- `guest-N.txt` contains a line `MANIFEST DIGEST`, then the guest boot ID,
  then the contents of `trial.sha256` followed by the driver output. The
  last line must be `PASS guest N`.
- `guest-N.clock` contains matches from the current kernel log for CPU
  stalls, long clocksource readouts, soft lockups or blocked tasks and
  from the hypervisor log for timer lag or a lost guest heartbeat. Read
  both logs successfully and require no matches. A missing file fails the
  audit. Any 60-second interval reaching 63 seconds also fails.
- `guest-N.journal` contains the two raw markers per job. Export using
  `journalctl -b --no-pager -o cat --grep='^s5 (ready|check) '`. Any
  additional diagnostics must be prefixed so they cannot duplicate markers.
- `guest-N.private.tar.gz` contains `skifflet-stage1` from `/var/lib`
  excluding bundles, plus `s5/controller.db` when present. Only process
  private archives from the controlled guest. Never publish these files.

On the analysis host use Python 3.11+ with SQLite deserialization support.
Verify all ten boots before writing to a fresh output directory.

```sh
python3 -B audit.py target/log "${MANIFEST:?}" --export target/checked
python3 -B analysis.py --samples target/checked/series.jsonl > target/checked/summary.csv
```

The audit checks the reviewed manifest, distinct boots, expected process
counts, paired journal timestamps and the full set of Skifflet intents,
bindings and termination evidence. On Docker it relies on the live
driver for container identities, exit codes and cleanup. Only the public
numeric observations and observer costs are exported. Run the analyzer
on the exported series to reproduce the paired summary.
