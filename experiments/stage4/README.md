# Stage 4 · Isolation, limits and guest reboot

Can one service run out of tasks or memory while systemd still records
its exit and a sibling keeps working? This [stage of the evaluation](../../docs/adr/0007-evaluation.md)
uses the [delegated hierarchy](../../docs/adr/0012-cgroup-ownership.md) and
the real [stage 1 OCI handoff](../stage1/README.md). See the
[observations and remaining questions](results/README.md).

## Trial design

The [driver](run.py) starts a fresh neighbor for each round and runs six
cases sequentially in separate transient units. It reserves a new identity
for every attempt and binds an Instance only after verified creation and
handoff. Automatic restarts are disabled. The guest uses local evidence
files and the journal. No database, network service or catalog participates.

| Case | Controlled change | Required evidence |
| --- | --- | --- |
| `controller` | Withdraw the PIDs controller from this unit's children only. | The parent retains its limit. The launcher refuses the leaf without `pids.max`. |
| `missing` | Remove the empty, limited leaf immediately before the final admission check. | Refuse to proceed before calling Youki. Both refusals require launcher exit 78, no attachment, no Instance and no application markers. |
| `deny` | Try to create a socket and a directory in writable private scratch. | Both calls return `EPERM`. Emit both markers and handle SIGTERM. |
| `cpu` | Spin for 1.2 seconds of wall time. | `nr_throttled` increases. Handle SIGTERM. |
| `memory` | Dirty at most 80 MiB page by page. | Local `max` and `oom` increase, `oom_kill` increases by one and the manager reports a kill. |
| `pids` | PID 1 makes at most 32 fork attempts. Children only pause. | Observe 32 tasks, `EAGAIN` and a `pids.events` denial. Ignore SIGTERM, require timeout and SIGKILL, then verify an empty subtree. |

The [static fixture](fixture.rs) checks its identity, environment,
descriptor table and socket denial before any case. Only `pids` adds the
x86-64 `fork` syscall to the [fixed seccomp policy](../stage1/config.template.json).
The launcher checks the exact rendered policy independently. The
[stage 4 hooks](limits.rs) are disabled in the default launcher build.

The service gets one CPU, 256 MiB and 128 tasks. The workload gets
`50000 100000` in `cpu.max`, 64 MiB and 32 tasks. The driver checks limits
and slice headroom before release. It requires no swap and at least 2 GiB
of available memory. Startup and stop timeouts are 15 s and 5 s. Runtime
limits are 25 s per case and 120 s for the neighbor. `OOMPolicy=continue`
lets the manager observe the workload's termination.

### What the observers check

- After verifying the blocked launcher, the driver attaches `strace` to it
  and follows its children. It checks the selected file operations in
  `SYSCALLS`, including failed attempts, against an allowlist of cgroup
  paths. It detaches and verifies both tracer IDs are zero before releasing
  init. Tracing a separate cleanup call checks for writes after collection.
  This covers the decoded paths of these calls in the fixed build. It
  cannot detect every way a process might change kernel state.
- The driver samples initial counters while init waits. `ExecStopPost`
  records the manager result from `.control` and snapshots final counters
  before the leaf disappears. The [auditor](audit.py) checks both identity
  and `populated 0`. It requires a matching result and unit collection
  within 10 s of entering the finish step. Journal sync and deletion are
  separate. After collection the first cleanup validates ownership and
  deletes the runtime state. A second pass must find it absent.
- The neighbor emits numbered stdout and stderr messages about every
  20 ms. The driver rechecks its original pidfd, start time, executable,
  manager, unit and placement around every case. The auditor requires
  consecutive numbers, a matching final count and progress on both
  streams during each case window, using journal monotonic timestamps.

## Build and verify

Use the [stage 1 build prerequisites](../stage1/README.md#build-and-validate)
on a Debian 13 amd64 build host. Start in `experiments/stage4`. Build the
feature variant into a separate directory so the regular launcher stays
available for prior stages.

```sh
export CARGO_TARGET_DIR="$PWD/target/launcher-build"
cargo build --manifest-path ../stage1/Cargo.toml --locked --release --features stage4
cargo test --manifest-path ../stage1/Cargo.toml --locked --release --features stage4
cargo clippy --manifest-path ../stage1/Cargo.toml --locked --release --all-targets --features stage4 -- -D warnings
cargo fmt --manifest-path ../stage1/Cargo.toml --check
install -m 0755 "$CARGO_TARGET_DIR/release/skifflet-stage1" target/launcher
rustup target add x86_64-unknown-linux-musl
rustfmt --edition 2021 --check fixture.rs limits.rs
rustc --edition=2021 -C linker=rust-lld -C opt-level=s -C panic=abort -C strip=symbols \
  --target x86_64-unknown-linux-musl fixture.rs -o target/fixture
python3 -B -m unittest -v test_audit
```

Extract the Debian tracing tools on the build host. Review package
versions and hashes. Only the tracer needs the private library directory.

```sh
mkdir -p target/packages target/tools
(
  cd target/packages
  apt-get download strace libunwind8
  for package in ./*.deb; do dpkg-deb -x "$package" root; done
  cp -L root/usr/bin/strace ../tools/
  for lib in libunwind.so.8 libunwind-ptrace.so.0 libunwind-x86_64.so.8; do
    cp -L "root/usr/lib/x86_64-linux-gnu/$lib" ../tools/
  done
)
sha256sum run.py audit.py target/fixture target/launcher target/tools/* ../stage1/run.py ../stage1/config.template.json
```

## Run in the disposable guest

Apply [ADR 0006](../../docs/adr/0006-isolation.md) and verify the
[reference VM](../../docs/adr/0010-host-compatibility.md) separately.
Require a clean snapshot, no shared folders or external workload access,
no other trials, and authorization for controlled exhaustion and guest
shutdown. Keep `/opt` and `/var/lib` on the same filesystem. Use the
original read-only stage 1 driver and template in `/opt/skifflet-stage1`.
Leave all previous launchers in place.

Transfer `run.py`, `audit.py`, `target/launcher` and `target/fixture` by
basename to a private staging directory and include `target/tools` as
`tools`. Verify all ten hashes against the reviewed build before installation.

```sh
sha256sum run.py audit.py fixture launcher tools/* /opt/skifflet-stage1/run.py /opt/skifflet-stage1/config.template.json
sudo install -d -m 0755 /opt/skifflet-stage4 /opt/skifflet-stage4/tools
sudo install -m 0555 launcher fixture run.py audit.py /opt/skifflet-stage4/
sudo install -m 0555 tools/strace tools/libunwind*.so.* /opt/skifflet-stage4/tools/
cd /opt/skifflet-stage4
sudo python3 -I -B run.py smoke manifest
```

The final line is SHA-256 of Python's `json.dumps(hashes, sort_keys=True).encode()`
over the map from installed paths to SHA-256 digests. Compare the map
and digest with the approved inputs. Set `MANIFEST` to that digest.
Record the printed run IDs privately. Stop at any failed check, preserve
evidence and inspect the guest before proceeding.

```sh
sudo python3 -I -B run.py smoke "${MANIFEST:?}"
sudo python3 -I -B run.py series "${MANIFEST:?}"
sudo python3 -I -B audit.py "${SERIES_ID:?}" > series.csv
```

Smoke runs one round. The main series runs five. Check for leftover
processes, mounts, units, cgroups and runtime state before the reboot test.

### Interrupt an attempt across guest boots

Run `sudo python3 -I -B run.py arm "${MANIFEST:?}"` in the guest. Save
the printed run ID as `ARM_ID` outside the guest. This completes one
`deny` trial, persists another intent before submission and starts a
live neighbor. The driver never requests shutdown. Verify the neighbor
is still active and reboot **only the disposable guest** within 60 seconds
of the ready message. If it has already stopped, the test is inconclusive.

Reconnect after the guest boot ID changes. Restore the two variables.
Recheck the host profile. Run recovery twice to check replay.

```sh
cd /opt/skifflet-stage4
sudo python3 -I -B run.py resume "${MANIFEST:?}" "${ARM_ID:?}"
sudo python3 -I -B run.py resume "${MANIFEST:?}" "${ARM_ID:?}"
```

Recovery checks the original completed result and verifies the old
unit is absent. A matching shutdown record preserves the active
invocation's exit. Without a record its state is interrupted. The
unsubmitted attempt must stay interrupted with no exit. Neither case
allows replacement. The driver verifies the old runtime metadata and
renames it to `retired` inside the original private attempt directory.
It never opens an old PID or calls the runtime on a previous boot's PID.

Run another smoke round and inspect the guest for leftovers. Keep
`/var/lib/skifflet-stage1` and `/var/lib/skifflet-stage4` private,
including all trace files. Export only reviewed counters and aggregates.
