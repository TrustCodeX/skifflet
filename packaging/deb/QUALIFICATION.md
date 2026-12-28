# Reproduce the amd64 package qualification

This procedure runs privileged fault injection on disposable guests.
Agree on scope and isolation under [ADR 0001](../../docs/adr/0001-record-decisions-first.md)
first. The release criteria are in [ADR 0024](../../docs/adr/0024-alpha-release-criteria.md)
and the package profile is in [ADR 0031](../../docs/adr/0031-linux-alpha-package.md).

## Build

Use a fresh Debian 13 amd64 builder, a non-root build account, the
checked-in stage 9 lockfile, Rust 1.101.0 with the musl target, Python 3,
build-essential, dpkg-dev, pkg-config and libseccomp-dev. Use a fresh, user-owned Cargo home at
`/usr/src/build/.cargo` to keep local user names out of Rust diagnostics.
Keep rustup in the build user's home. From the repository root run

```sh
export CARGO_HOME=/usr/src/build/.cargo
rustup target add x86_64-unknown-linux-musl
cargo fetch --manifest-path experiments/stage9/Cargo.toml --locked --target x86_64-unknown-linux-gnu
CARGO_NET_OFFLINE=true bash packaging/deb/build.sh
python3 -IB packaging/deb/verify_package.py packaging/deb/target/skifflet_0.1.0~alpha.1_amd64.deb
python3 -IB packaging/deb/prepare.py
```

Repeat the build with a fresh Cargo target directory at the same path
and compare the Debian package hashes. Inspect the archive, control
scripts, manifest and linked libraries. Keep credentials outside the
builder. No general payload or downloaded image enters an OCI bundle.

## Guest preparation

Use a clean dedicated VM per profile. Check the VM UUID against the
hypervisor. Use 8 GiB per guest. The Debian profile uses four vCPUs
and eight concurrent cases. The Ubuntu profile uses two vCPUs and six
concurrent cases. Keep shared folders and agent forwarding disabled.
Use loopback-only management. Use the [preflight](preflight)
and [operator instructions](README.md). Refuse an existing installation,
test drop-in or retained guest state. Keep the operator connected during
fault injection and inspect failures before proceeding.

Install the package with APT after checking its SHA-256. Confirm that
the service remains inactive, `dpkg --verify skifflet` has no output,
`skifflet --version` matches and `sudo skifflet doctor` passes. As root,
place the package, the contents of `packaging/deb/target/review`, and
`startup.sh`, `validate.sh`, `measure.py`, `gates.py` and `summarize.py` in
`/opt/skifflet-alpha-review`. Use root ownership, 0755 on directories,
0555 on the fixture and 0644 on files. Keep all intermediate data private.

## Run as root from the review directory

1. Run `bash startup.sh smoke`. After the unit exits successfully, run
   `bash validate.sh startup smoke`. Repeat with `series` for 100 rounds.
   Pass the recorded concurrency as the second argument of `startup.sh`
   (default eight). Keep profiles separate.
   The review service temporarily runs the stage 8 driver in the
   controller cgroup. It uses a byte-identical copy of the packaged
   executable for all launcher, stop, cleanup and timer calls. This
   isolates the startup protocol. The next test exercises the Rust
   controller itself. No permanent service drop-in is installed.
   Run `python3 -IB gates.py /root/alpha-series` to compare the executor
   entry and save acknowledgement for all 1,600 invocations. Check for
   1,100 acknowledgements, 500 withheld starts and 100 results each
   for the exit-0 and exit-42 fixtures. Reproduce the aggregate counts
   with `python3 -IB summarize.py /root/alpha-series.csv`.
2. Run `bash validate.sh before`. The temporary qualification setting
   admits the fixed stage 9 fault cases and raises the active ceiling
   to eight. Wait for the separate reboot checkpoint. Reconfirm guest
   identity and reboot only that VM. Run `bash validate.sh after`.
   The driver restores the drop-in after reboot and retires it after
   the recovery check. Inspect `/root/engine.csv`.
3. Run `bash validate.sh catalog` under the shipping service configuration.
   Compare `/root/catalog.csv` with the [reference](../../experiments/stage10/results/trace.csv).
   The stage 10 driver also compares all 92 synthetic assessments.
4. Run `bash validate.sh package`. The observer samples guest memory and
   every process under the controller and workload cgroups, checks the
   query for side effects, exercises removal and reinstallation and
   recovers the original job result. Check for remaining units, timers,
   cgroups and sockets. Keep the stopped ledgers on the guests.
   Count short-lived manager queries separately from the controller
   and workload processes. Aggregate resident PSS covers the same
   identities throughout each observation window.

Use a fresh guest or a separately verified clean ledger after a failed
run. Preserve the failed records and check for residual workloads first.
Publish aggregate results only. Shut down the disposable VMs after review.
