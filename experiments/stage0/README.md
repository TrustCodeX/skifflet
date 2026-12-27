# Stage 0 · Can PID 1 take over a waiting process?

This experiment tests the [handoff proposal](../../docs/adr/0011-process-ownership-and-lifecycle.md)
before introducing an OCI runtime. It runs only built-in fixtures. The
[first series](results/README.md) covers immediate exits, launcher loss and
stops on one guest. The controller, Youki, OCI bundles, SQLite, network
services and catalog are outside this experiment.

## What the test observes

1. [The driver](run.py) commits an intent and creates a fresh transient
   service under `skifflet.slice`. Only an attempt that reaches `created`
   binds the reserved Instance ID through the invocation. The driver uses
   a private evidence directory per attempt and disables automatic restarts.
2. PID 1 launches the [Rust helper](src/main.rs) as its direct child.
   The helper sets limits in a delegated leaf. One [`clone3` call](src/linux.rs)
   requests a sibling, a pidfd, private namespaces and placement in that
   leaf. The helper and the sibling have separate address spaces.
3. The [fixed fixture](src/fixture.rs) sets up its sandbox and waits on
   a private socket. The driver independently checks process identity,
   namespaces, mounts, descriptors, privileges, filters and both levels
   of cgroup limits before acknowledging creation.
4. The launcher sends one pidfd with `MAINPIDFD=1`, `READY=1` and
   `NOTIFYACCESS=none`. Both launcher and driver read back the manager's
   main process. The driver repeats its host observation while holding a
   second pidfd. The two driver checkpoints are test instrumentation. A
   missing acknowledgement blocks release and fails the trial.
5. The launcher records intent to start and writes one release byte.
   The fixture closes the gate, writes one marker to each journal stream
   and exits or waits for a signal. A start record alone cannot prove the
   byte was consumed. An interrupted launcher closes its end of the socket.
6. The manager invokes a separate, short-lived `ExecStopPost` writer.
   The driver waits for both the service and cgroup to disappear before
   reading the result, then checks both markers against the manager's
   invocation ID. The [audit](audit.py) checks the identity chain and
   compares all records against the series summary.

## Build and test without root

From this directory, use a Rust toolchain with the static Linux x86-64
target and Python 3.11 or later. The build host may be a different platform.

```sh
rustup target add x86_64-unknown-linux-musl
export CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER=rust-lld
cargo build --locked --release --target x86_64-unknown-linux-musl
cargo fmt --check
cargo clippy --locked --target x86_64-unknown-linux-musl --release -- -D warnings
python3 -B -m unittest -v test_audit
```

## Review the fixture before running as root

Use only a dedicated [reference VM](../../docs/adr/0010-host-compatibility.md)
with a clean snapshot, private management access, no production routes,
no shared folders or credentials and no other container engines. Follow
[ADR 0006](../../docs/adr/0006-isolation.md) and obtain approval for the
specific experiment. The driver checks a subset of the prerequisites.
It cannot establish that a guest is disposable or that its network is safe.

- Review the exact executable, driver and policy. The root and seccomp
  policy are constructed by the hashed binary. The root is an empty,
  read-only tmpfs with one private 8 MiB scratch mount. No procfs, device
  tree, host bind mounts or external executables are needed.
- Reserve UID and GID 65532. The child drops all capabilities, clears its
  environment and closes unrelated descriptors. The syscall allowlist
  contains read, write, close, exit, exit_group, pause and rt_sigreturn.
  A socket creation attempt must fail with EPERM before the gate opens.
- The workload leaf gets half a CPU, 64 MiB and 32 tasks. The service gets
  one CPU, 256 MiB and 128 tasks. Startup, stop and runtime limits are 15,
  5 and 20 seconds. The guest needs Python 3, systemd tools, journald,
  writable local storage and a working system bus.
- Before installing, compare the SHA-256 digests of the binary and scripts
  on the build host and the guest. Keep all destinations root-owned.
  Never replace the executable during a series. Do not run unreviewed
  binaries or accept user-supplied workloads.

Transfer `target/x86_64-unknown-linux-musl/release/skifflet-stage0`,
`run.py` and `audit.py` to a private staging directory in the guest.
From that directory, set `BINARY_SHA256` to the digest reviewed on the
build host and run the following.

```sh
sha256sum skifflet-stage0 run.py audit.py
sudo install -d -m 0755 /opt/skifflet-stage0
sudo install -m 0755 skifflet-stage0 run.py audit.py /opt/skifflet-stage0/
cd /opt/skifflet-stage0
sudo python3 -I run.py probe --binary-sha256 "${BINARY_SHA256:?}"
sudo python3 -I run.py smoke --binary-sha256 "$BINARY_SHA256"
sudo python3 -I run.py series --jobs 4 --binary-sha256 "$BINARY_SHA256"
```

Stop on any failure. The probe exercises setup and handoff but never
sends the release byte. Smoke runs the probe and one of each case.
A series repeats smoke and then runs 100 rounds of eight races, up to
four services at a time. Expected nonzero exits and signals will appear
in the journal. Review unexpected failures before retrying.

The driver prints a series ID. Use it for the offline evidence check.

```sh
sudo python3 -I audit.py "${SERIES_ID:?}" > observations.csv
```

Private files under `/var/lib/skifflet-stage0` include host and process
identifiers. Keep them on the VM. Review only the exported CSV for sharing.
The driver preserves evidence across runs. Restore the clean snapshot when
the evidence is no longer needed. No persistent Skifflet service is installed.
