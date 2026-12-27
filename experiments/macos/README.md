# Skifflet on Apple silicon · Local compatibility trial

A native Swift command boots a single disposable Linux ARM64 guest,
checks three real OCI workloads and exits after the guest powers off.
The guest runs the [Rust launcher](../stage1/src/main.rs) with Youki
`libcontainer` 0.9.0 and systemd. See [ADR 0015](../../docs/adr/0015-macos-linux-guest.md)
for the boundaries and the [local report](results/README.md) for evidence.

## Run a local build

Keep `skifflet-mac`, `Image` and `guest.cpio.gz` together in a trusted
directory. From `experiments/macos`, as a regular user, run

```sh
./target/skifflet-mac doctor
./target/skifflet-mac smoke
```

`doctor` checks virtualization support, the two embedded input hashes and
the VM configuration without starting Linux. `smoke` starts a fresh VM,
executes the fixed plan below and prints the checks after shutdown.
Interrupt with Ctrl+C to abort. The command returns nonzero if the guest
fails, the owner is interrupted or the transcript is incomplete. The run
needs no Docker service, network, administrator rights or installed agent.

| Invocation | Expected outcome |
| --- | --- |
| Short job | Normal exit 0, both journal markers |
| Failing job | Application exit 42, both markers and the matching manager result |
| Service | Catch SIGTERM and exit 0 with both markers |

The CLI accepts no command, image, mount or network arguments. There is no
persistent VM, background daemon, TCP listener, guest login or catalog.
This path only tests the prepared workloads. Closing the owner destroys
the guest and all its local records.

## Build from source

Use an Apple silicon Mac with the Swift compiler and macOS SDK from Xcode,
Rust with rustup, Python 3.11 or newer and Docker with a local Linux ARM64
builder. Zig 0.14.1 can be on `PATH` or selected with `ZIG_BIN`. Otherwise
the script obtains that version through `uv`. The tested tool versions
are in the report. Start in `experiments/macos`.

```sh
rustup target add aarch64-unknown-linux-gnu aarch64-unknown-linux-musl
./build.sh
python3 -B -m unittest -v test_session
```

Review the [build script](build.sh) and [guest file list](assemble.sh)
before use. A temporary Debian container downloads packages from signed
repositories and assembles a kernel and initramfs. It receives only
explicit build inputs via `docker cp`. There are no bind mounts. The
script pins the base image digest, kernel package and kernel image hashes.
It checks the systemd and libseccomp revisions. If a required Debian
revision leaves the mirrors, review replacements and rerun the trial.
Package metadata and archive timestamps can change between builds.

The Rust build reuses the stage 1 lockfile and target directory with the
`arm64-guest` feature and the native AArch64 seccomp architecture. The
amd64 build remains separate. The ARM fixture is statically linked.
The script signs the Swift executable locally with the
[virtualization entitlement](https://developer.apple.com/documentation/virtualization/adding-the-virtualization-entitlement-to-your-project).
This ad hoc signature is for testing a local build. It provides no
distribution identity or notarization. The two image hashes guard against
accidental replacement. Keep the entire build directory under trusted
ownership and do not change files while launching.

## Inside the session

1. [The host](Skifflet.swift) uses Apple's
   [Virtualization framework](https://developer.apple.com/documentation/virtualization)
   with two virtual CPUs, 1 GiB RAM, entropy and an output-only serial port.
   It supplies no disk, network adapter, host socket or shared directory.
2. [Early init](init) builds a 512 MiB memory-backed root and switches
   to Debian's systemd as PID 1. A [one-shot unit](session.service)
   runs the [guest observer](guest.py). The guest checks the platform,
   cgroup controllers, journal, idle identity, input digests and seccomp
   policy. The only network interface is loopback.
3. The observer runs the [stage 1 driver](../stage1/run.py) and
   [evidence auditor](../stage1/audit.py) for each invocation. The existing
   safeguards apply before release, including separate namespaces, UID and
   GID 65532, no capabilities, per-workload limits and verified ownership.
   The observer checks distinct manager and reserved Instance IDs, results
   from `.control`, both log streams, collection and runtime deletion.
4. The guest emits a fixed sequence of versioned records and powers off.
   The host limits total console input to 256 KiB, checks the order and
   contents of the records and requires a normal VM stop. It does not
   forward guest text to the terminal. The outer session deadline is
   75 seconds. The service deadline inside the guest is 45 seconds.

`self-test` checks the serial parser without booting Linux.
[test_session.py](test_session.py) also tests altered images, interrupted
ownership and five complete boots. Run it while other VM activity is
stable, since it checks differences in the host VM process list.
