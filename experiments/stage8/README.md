# Stage 8 · Cancel a start and bound the wait for OCI release

This [ADR 0021](../../docs/adr/0021-startup-cancellation-and-deadline.md)
experiment asks whether an init waiting for OCI start can outlive both
the launcher and its controller indefinitely. See the [results](results/README.md)
and [original failure](../../docs/adr/0011-process-ownership-and-lifecycle.md#launcher-loss-before-oci-start).
The trial runs fixed fixtures with no controller process. An independent
driver prepares the units, verifies the handoff and observes the outcome.

## Two decisions

1. **May the launcher send start?** A writer flushes a unique file,
   hard-links it as `decision` without replacement and flushes the directory.
   Only the original successful release writer can call `Container::start`.
   An explicit cancellation can win while the launcher is at its final
   checkpoint. The resumed launcher must record its refusal. The stop
   path requests teardown of the original unit.
2. **Did trusted init get past the wait?** The [Rust guard](startup.rs)
   wraps the default Youki executor. Since the Linux alpha review, the
   executor waits for the launcher to sync the runtime state and set a
   separate acknowledgement word after the start notification. See the
   [fast-exit finding](../../docs/adr/0021-startup-cancellation-and-deadline.md).
   Expiry remains armed during this wait. Once acknowledged, a
   compare-and-exchange competes with the timer helper for the same waiting
   word. Passage disarms the expiry action. Expiry prevents late execution.
   Only a matching process in the original boot, invocation, manager unit and
   cgroup can be targeted. A unit already stopping keeps its existing stop.
   The manager alone delivers stop signals.

The gate uses aligned atomic words in a new, private, zero-filled 4 KiB
file for this invocation. The launcher maps it before creating init and
closes the descriptor. Init inherits the shared mapping through the
process creation path. Successful exec discards it. The checker opens
the existing file without creation. The file is outside all workload
mounts and remains as private evidence. Never reuse a gate across boots.
Only the fixture can run after passage. Even a passed gate cannot establish
a successful exec, a signal handler, readiness or caller reachability.

The [driver](trial.py) reuses the [stage 1 checks](../stage1/run.py) and
[OCI template](../stage1/config.template.json). It verifies the manager's
timer state, trigger and monotonic deadline before allowing handoff.
The launcher checks the arm record and remaining time. The helper runs in
its own system service outside the workload leaf. When the first helper
deliberately exits 75 after claiming expiry, the manager retries against
the original gate. A new timer would invalidate this check.

## Budgets and cases

Use a disposable [Debian amd64 guest](../../docs/adr/0010-host-compatibility.md)
under [ADR 0006](../../docs/adr/0006-isolation.md). Obtain agreement on
scope and isolation before running. No exposed socket, host share,
workload network, credential, registry, external bundle or user command.
Require a reviewed input manifest. Each workload has half a CPU, 64 MiB
and 32 tasks. Use at most eight concurrent jobs. A replacement starts
only after its predecessor has been collected.

| Scope | Budget |
| --- | --- |
| Manager startup | 15 seconds until handoff. Confirm unlimited service lifetime. |
| Startup timer | 1.2 seconds from activation. Use 3 seconds for the exit-0 predecessor to overlap the replacement. Accuracy setting 1 ms. |
| Helper | Two starts per 30 seconds, restart after 50 ms on failure. Each start has a two-second timeout, 32 MiB and 16 tasks. |
| Stop | 1.2 seconds for the manager stop timeout. Optional observer checks for up to one second. |
| Test oracle | Require checker entry less than two seconds after the deadline. Collect the three abandoned starts within four seconds of the deadline. |
| External safety | Independent 18-second driver watchdog per attempt. Any intervention fails the trial. It is outside the workload unit and depends on the driver remaining alive. |

| Case | Expected observation |
| --- | --- |
| `armfail` | Withhold the arm record. Fail before handoff or release. |
| `cancel` | Cancel before waking the launcher. No start, gate entry or markers. |
| `unclaimed`, `claimed` | Kill the launcher after handoff, before or after claiming release, before sending start. Timer collects waiting init. |
| `retry` | Repeat the claimed case and fail the first checker. Distinguish the second manager invocation. |
| `expiry` | Hold the executor until expiry wins. Init refuses passage and exits 125. |
| `race` | The checker signals its arrival just before its atomic operation. Both actors compete. Accept only passage with exit 0 and both markers or refusal with exit 125 and neither marker. |
| `badexec` | After passage attempt exec of one fixed absent target. Map ENOENT to 126, with no application markers. |
| `exit0`, `exit42` | Preserve both immediate results and both streams after collection. |
| `replacement` | Reuse only the logical workload. The old timer fires while the new process runs. Verify its original identity afterward. |
| `lost` | Kill the launcher after the library call returns, before a reply to the caller. The same process must outlive the timer. |
| `fast-direct`, `fast-observed` | Request stop after handler installation. Require handled exit 0 in both cases. |
| `slow-direct`, `slow-observed` | Delay handler installation by 500 ms using the stage 8 build of the fixture. Request stop before installation. Direct signaling is a negative control expected to time out. Require an observed wait and exit 0 with the observer. |

## Reproduce

The following checks need only Python 3.11 or newer. Run from this directory.

```sh
python3 -B -m unittest -v test_audit
```

On an x86-64 Linux build host with the [stage 1 prerequisites](../stage1/README.md#build-and-validate),
build the launcher and fixture with the matching opt-in flag. Use a
separate target directory for this example.

```sh
export CARGO_TARGET_DIR="$PWD/target"
cargo build --manifest-path ../stage1/Cargo.toml --locked --release --features stage8
cargo clippy --manifest-path ../stage1/Cargo.toml --locked --release --features stage8 -- -D warnings
mkdir -p target/files
cp target/release/skifflet-stage1 target/files/skifflet-stage8
rustc --edition=2021 -C linker=rust-lld -C opt-level=s -C panic=abort -C strip=symbols \
  --cfg 'feature="stage8"' --target x86_64-unknown-linux-musl ../stage1/fixture.rs -o target/files/fixture
cp ../stage1/run.py target/files/stage1.py
cp ../stage1/config.template.json audit.py trial.py target/files/
(cd target/files && sha256sum audit.py config.template.json fixture skifflet-stage8 stage1.py trial.py > trial.sha256)
sha256sum target/files/trial.sha256
```

Review the six hashes and the manifest digest independently. Binary
hashes can change with the toolchain. Transfer those six files and
`trial.sha256` into a new root-owned directory
`/opt/skifflet-stage8/<manifest-digest>` on the isolated guest. Require
read-only files, mode 0555 for both executables and no untrusted directory
writers. Do not reuse a writable checkout. Verify the manifest again.
From the installed directory run the smoke trial first. Only after all
16 cases pass, run the series with identical inputs.

```sh
sha256sum -c trial.sha256
sudo python3 -IB trial.py smoke --jobs 8
sudo python3 -IB trial.py series --jobs 8
```

Keep the batch ID printed on the first line private. For an independent
second pass, install the reviewed [review.py](review.py) beside the
verified auditor. It never controls services. From the same directory,
supply the private batch ID as `BATCH`. Add `--smoke` for the pilot.

```sh
sudo python3 -IB review.py /var/lib/skifflet-stage8 "$BATCH" "${PWD##*/}" > series.csv
```

The second pass reopens every record, checks the actual gate bytes,
reconstructs the bundle template, validates unique identities across
rounds and rejects unindexed attempts. Compare its CSV byte for byte
with the CSV portion of the driver output. Inspect manager, process,
mount, runtime and cgroup inventories separately. Retain private records
under `/var/lib/skifflet-stage8`. Publish only the sanitized rows and
reviewed hashes. A failure stops the series. Inspect the exact owned
units before any teardown. Discard the guest if ownership is uncertain.
