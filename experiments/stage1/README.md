# Stage 1 · Transfer a real OCI init to systemd

Can the [stage 0 handoff](../stage0/README.md) survive a runtime-created
process tree and a separate application exec? This opt-in experiment
embeds [Youki v0.9.0](https://github.com/youki-dev/youki/releases/tag/v0.9.0)
in a temporary Rust launcher. It runs one reviewed static executable from
a local OCI bundle. Read the [results and limits](results/README.md)
before interpreting a successful run.

## What runs

1. [The driver](run.py) persists intent and renders the [fixed configuration](config.template.json).
   Each bundle contains `config.json` and `rootfs/fixture` plus empty mount
   points. Only the fixed fixture mode and a fresh invocation ID vary.
   No image pull, shell, hooks, host bind mounts or user-provided input
   are involved. The service has separate launcher and workload leaves.
2. [The launcher](src/main.rs) checks its parent, bundle and digests,
   pre-creates the limited workload leaf and invokes `ContainerBuilder`
   with `as_sibling(true)`, `with_systemd(false)`, `with_detach(true)` and
   zero preserved descriptors. The OCI cgroup path is the absolute path
   to that leaf. The host's service manager remains the only unit owner.
3. The driver validates the library's `created` state and resource path,
   the host parent, start time, namespaces, descriptor flags, permissions,
   limits and effective mount flags. It checks that the intermediate
   process has left the workload leaf. Two independently opened pidfds
   identify the waiting init. The launcher sends [one of them](src/linux.rs)
   to PID 1 and both sides verify the manager's new main process.
4. Only then may the launcher call `Container::start`. It never retries
   an ambiguous release. The [payload](fixture.rs) checks its environment,
   PID, UID, GID, supplementary groups, descriptor table and seccomp denial
   before emitting a marker on each output stream. Jobs exit 0 or 42.
   The service fixture catches or ignores SIGTERM.
5. The [bounded stop observer](src/stop.rs) runs only during shutdown.
   It checks the original process and the fixture executable before
   inspecting SIGTERM disposition. It waits up to one second. The manager
   owns signal delivery and deadlines. See the [direct-stop failures](results/direct-stop.csv)
   for the reason for this experimental variation.
6. `ExecStopPost` publishes the manager's result without replacing a
   previous record. Once the unit and cgroup disappear, the driver reads
   that evidence and checks the journal. A separate cleanup call verifies
   the invocation, bundle, hooks, cgroup, recorded PID and stopped state
   before calling `Container::delete(false)`. A mismatch stops the trial.
   The guest retains intent, bundle and evidence for inspection.

## Review and isolation

Follow [ADR 0006](../../docs/adr/0006-isolation.md) and the
[reference host profile](../../docs/adr/0010-host-compatibility.md).
Use a dedicated disposable Debian 13 x86-64 VM, a clean snapshot, no
production routes, no remote credentials, restricted management access
and an otherwise idle runtime environment. Review the guest separately.
The driver cannot establish all those properties. Require explicit
approval of the experiment and its boundaries.

- `libcontainer` and `libcgroups` are pinned to 0.9.0 with default features
  disabled. The selected features are v2 and libseccomp for the former and
  v2 for the latter. Both published crates identify upstream revision
  `75e71b2c7e2901e8987dc63db6c075f51c13d373`. The
  [CLI](https://github.com/youki-dev/youki/blob/v0.9.0/crates/youki/src/main.rs)
  protects its executable outside the library. Our [startup guard](src/protect.rs)
  requires re-execution from a sealed memfd before creation. It keeps only
  the required unit variables. The launcher clears supplementary groups.
- Review the [sibling option](https://github.com/youki-dev/youki/blob/v0.9.0/crates/libcontainer/src/container/init_builder.rs),
  [intermediate process](https://github.com/youki-dev/youki/blob/v0.9.0/crates/libcontainer/src/process/container_intermediate_process.rs)
  and [v2 attachment path](https://github.com/youki-dev/youki/blob/v0.9.0/crates/libcgroups/src/v2/manager.rs)
  together. The service sees the cgroup hierarchy read-only except for
  its own subtree. Do not switch to another driver on failure.
- Verify the unused UID and GID 65532. All capabilities are dropped.
  The profile uses a read-only root, private namespaces, restricted procfs,
  read-only private devices and 8 MiB scratch. Extra default device nodes
  have mode 000. A default-deny syscall policy covers the final Youki
  handshake, exec and payload. A private listening socket can exist before
  exec. All extra descriptors must be close-on-exec.
- CPU, memory and task budgets follow [ADR 0012](../../docs/adr/0012-cgroup-ownership.md).
  The service uses 15 seconds for startup, 6 for runtime and 5 for stop.
  These short deadlines are for the fixed fixtures. They would terminate
  a legitimate long-running application.

## Build and validate

Use a Linux x86-64 build host with Rust, a C linker, Python 3.11 or newer
and the Debian `libseccomp-dev` package. Run from this directory. The guest
needs `libseccomp2`, Python, systemd tools and journald. The guest can stay
offline. No container daemon or installed runtime CLI is needed.

```sh
rustup target add x86_64-unknown-linux-musl
cargo build --release --locked
rustc --edition=2021 -C linker=rust-lld -C opt-level=s -C panic=abort -C strip=symbols \
  --target x86_64-unknown-linux-musl fixture.rs -o target/fixture
cargo fmt --check
cargo clippy --locked --release -- -D warnings
python3 -B -m unittest -v test_audit
sha256sum target/release/skifflet-stage1 target/fixture config.template.json run.py audit.py overlap.py
```

Transfer these six files into a private staging directory on the guest,
using their basenames. Compare the digests to the build host. Set `BIN`,
`PAYLOAD`, `POLICY` and `DRIVER` to the reviewed SHA-256 values of the
launcher, fixture, template and driver. Keep `/opt` and `/var/lib` on
the same local filesystem for the fixture hard link. Never replace a
file during a run.

```sh
sha256sum skifflet-stage1 fixture config.template.json run.py audit.py overlap.py
sudo install -d -m 0755 /opt/skifflet-stage1
sudo install -m 0555 skifflet-stage1 fixture run.py audit.py overlap.py /opt/skifflet-stage1/
sudo install -m 0444 config.template.json /opt/skifflet-stage1/
cd /opt/skifflet-stage1
sudo python3 -I run.py series --jobs 8 --binary-sha256 "${BIN:?}" \
  --fixture-sha256 "${PAYLOAD:?}" --template-sha256 "${POLICY:?}"
sudo python3 -I audit.py "${SERIES_ID:?}" > series.csv
```

Choose `probe` for create, transfer and cancellation without start, or
`smoke` for a single pass through every case. The full series includes
both gates, followed by 100 rounds of eight cases. Save the printed ID
as `SERIES_ID` before auditing. Stop on any failed prerequisite. In-flight
trials may finish after a failure. Retain all their evidence too.

The supplementary [overlap test](overlap.py) deliberately submits the
same real stop request before releasing the final driver checkpoint.
Run it separately. The test changes request ordering in the driver only.
An observation that never had to wait fails this test.

```sh
sudo python3 -I overlap.py "$BIN" "$PAYLOAD" "$POLICY" "${DRIVER:?}"
sudo python3 -I audit.py "${OVERLAP_ID:?}" > overlap.csv
```

Keep raw records under `/var/lib/skifflet-stage1` private. The
[auditor](audit.py) checks each identity chain, stored configuration,
payload digest, actual handoff, manager result and cleanup before
exporting a small CSV. Review the export before sharing. Preserve
diagnostics for failed attempts. Restore the guest snapshot only after
the evidence is no longer needed.
