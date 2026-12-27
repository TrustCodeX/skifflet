# Stage 2 · Recover a running OCI workload after controller loss

Can a replacement controller identify the original process and Instance
while the application keeps writing to both journal streams? This opt-in
experiment covers the [controller loss row of ADR 0007](../../docs/adr/0007-evaluation.md#advance-one-question-at-a-time).
See the [observations and limits](results/README.md) for the measured scope.

## One trial

1. The [driver](run.py) prepares a fresh, private bundle with the
   [stage 1 template](../stage1/config.template.json) and a static
   [numbered fixture](fixture.rs). It reserves one Instance ID for a
   specific workload, Service key (`example.test`, `lab`, `fixtures`,
   `numbered`), declaration revision and invocation. The fixture has no
   Interfaces or Dependencies. It inherits no application control channel.
2. systemd starts the [Rust controller](src/main.rs) in a transient service
   under `system.slice`. Its [local store](src/store.rs) creates one SQLite
   database for this trial and commits intent before requesting a workload
   unit. It checks foreign keys, rollback journaling and `synchronous=EXTRA`.
   A directory lock excludes a second writer for the same attempt.
3. The [host adapter](src/host.rs) subscribes to property changes on the
   system bus, enumerates workload units and requests the unchanged
   [stage 1 launcher](../stage1/src/main.rs) once. The workload runs in
   `skifflet.slice`. The observer checks isolation, creation and transfer
   before release. The controller binds the reserved Instance only after
   seeing matching creation, handoff, start intent and the live executable.
4. The driver holds a pidfd across both outages. After the launcher's exit,
   it stops the controller once with `systemctl stop` and once with SIGKILL
   directed at the controller unit's main process. The order alternates.
   Each time it checks controller death and unit collection, waits at least
   150 ms, samples the workload again and starts a fresh controller in
   `recover` mode. A controller `ExecStopPost` records the actual exit.
   With `KillMode=mixed` the graceful request goes to the controller first,
   allowing an in-flight `systemctl` child to return. The manager can still
   force cleanup of the entire unit. The driver checks this property and
   `Restart=no` every time it starts the controller.
5. Each recovery opens the existing database, compares the original request
   and checks the boot, unit, systemd invocation, process start time, parent,
   pidfd, executable and cgroup. It commits a new observation against the
   original binding. This path cannot request a launch or insert a creation.
   Bus events prompt a fresh read. The controller also checks every 100 ms
   while attached. A mismatch fails the trial and leaves evidence for review.
6. After the second recovery the driver stops the third controller normally
   for teardown. It rechecks the workload before requesting a graceful stop.
   The fixture writes its final count on both streams. After unit collection,
   the driver checks exit evidence and asks the original launcher for
   non-forced cleanup.

The [auditor](audit.py) verifies all three controller observations, the
actual termination modes, the matching OCI process and the final result.
It checks each stream in journal order from 1 to its declared final count.
Each controller-free interval must contain at least five numbered records
per stream. A gap, duplicate, reordered line, missing tail, unpaired count
or wrong identity fails the run. Monotonic journal timestamps measure when
journald received the records. They do not measure exact application write
latency. Counts exclude the two final markers.

## Safety and scope

Follow [ADR 0006](../../docs/adr/0006-isolation.md) and the
[stage 1 review](../stage1/README.md#review-and-isolation). Use only an
approved disposable Debian 13 amd64 VM with the reviewed snapshot, private
SSH management and restricted network. Verify the host separately. No
catalog, credentials, controller socket or other workload is needed. Never
use a production guest. The controller and observer are privileged.

Keep the stage 1 launcher, template and driver installed at their original
paths. The launcher requires working directories below
`/var/lib/skifflet-stage1`. Each trial uses a fresh directory there and
the driver takes the same exclusive experiment lock. Stage 2 stores its
series descriptors under `/var/lib/skifflet-stage2`. Keep both trees private.
The test payload uses the original `term` command and seccomp allowlist.
It uses `poll` with zero descriptors for its 10 ms delay.

The original workload CPU, memory and task limits, 15 s startup and 5 s stop
deadlines still apply. The test bounds the workload lifetime at 30 s and
each controller lifetime at 40 s. The faults occur after verified execution.
The [startup races](../../docs/adr/0011-process-ownership-and-lifecycle.md#outcome)
remain open. A deadline or admission failure stops the series. Preserve
evidence and check for surviving units, processes, mounts and runtime
directories before any further trial.

## Build and check

Use a Linux x86-64 build host with Rust 1.100, a C compiler for bundled
SQLite and Python 3.11 or later. Keep the repository layout because the
controller embeds the reviewed OCI template. Build and install the
[stage 1 prerequisites](../stage1/README.md#build-and-validate) first.
Use root-owned, read-only files for the launcher, template and driver.
Keep `/opt` and `/var/lib` on the same filesystem for the fixture hard link.
Run these commands in `experiments/stage2`.

```sh
cargo build --locked --release
cargo test --locked --release
cargo fmt --check
cargo clippy --locked --release --all-targets -- -D warnings
rustfmt --edition 2021 --check fixture.rs
rustup target add x86_64-unknown-linux-musl
rustc --edition=2021 -C linker=rust-lld -C opt-level=s -C panic=abort -C strip=symbols \
  --target x86_64-unknown-linux-musl fixture.rs -o target/fixture
python3 -B -m unittest -v test_audit
sha256sum target/release/skifflet-stage2 target/fixture run.py audit.py
```

Transfer these four files into a private guest staging directory. Compare
all digests to the build host, including the three original stage 1 inputs.
Install only reviewed files and never change them during a run.

```sh
sha256sum skifflet-stage2 fixture run.py audit.py
sudo install -d -m 0755 /opt/skifflet-stage2
sudo install -m 0555 skifflet-stage2 fixture run.py audit.py /opt/skifflet-stage2/
cd /opt/skifflet-stage2
sudo python3 -I -B run.py smoke manifest
```

Review all seven file hashes printed above and the expected behavior before
setting `MANIFEST` to the approved digest. The manifest hashes the sorted
JSON map of installed paths to file digests. Use the ID printed by each run
when auditing. A smoke trial is separate from the 100-trial series.

```sh
sudo python3 -I -B run.py smoke "${MANIFEST:?}"
sudo python3 -I -B audit.py "${SMOKE_ID:?}"
sudo python3 -I -B run.py series "${MANIFEST:?}"
sudo python3 -I -B audit.py "${SERIES_ID:?}" > series.csv
```

Review the export before publication. Only trial numbers, fault order and
line counts belong in the public CSV. The driver checks one running replica
per trial. Recovery of an exit while the controller is down belongs to stage 3.
