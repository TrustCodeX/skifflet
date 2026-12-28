# Skifflet on Apple silicon · Local compatibility trial

A native Swift command boots one disposable Linux ARM64 guest per
session. Open an Alpine shell, run a short command in Alpine or BusyBox,
try the official Docker Hub hello-world image or run a local smoke test
with three fixed OCI workloads.
The guest runs the [Rust launcher](../stage1/src/main.rs) with Youki
`libcontainer` 0.9.0 and systemd. See [ADR 0015](../../docs/adr/0015-macos-linux-guest.md)
for the boundaries and the [local report](results/README.md) for evidence.

## Run a local build

Keep `skifflet-mac`, `Image` and `guest.cpio.gz` together in a trusted
directory. The build creates `target/skifflet` as a local link to the
same executable. From `experiments/macos`, as a regular user, run

```sh
./target/skifflet doctor
./target/skifflet run -it alpine sh
./target/skifflet-mac run alpine cat /etc/os-release
./target/skifflet-mac run alpine sh -c 'echo "Alpine $(cat /etc/alpine-release)"; uname -m; id'
./target/skifflet-mac run busybox sh -c 'busybox | head -1; echo "Hello, Skifflet!" | tr a-z A-Z'
./target/skifflet-mac run hello-world
./target/skifflet-mac smoke
```

`doctor` checks virtualization support, the two embedded input hashes and
the VM configuration without starting Linux. All execution commands
require a regular user. Docker is only used during the build.
The command returns nonzero if the guest fails, the owner is interrupted
or the transcript is incomplete.

## Interactive Alpine shell

To use the short name in your current terminal, start in `experiments/macos`.

```sh
export PATH="$PWD/target:$PATH"
skifflet run -it alpine sh
```

Wait for `skifflet:/$ `. Run these commands inside the guest.

```sh
cat /etc/alpine-release
tty
id
stty size
echo hello | tr a-z A-Z
cd /tmp
echo "one session" > example
cat example
exit 42
```

Back on the Mac, `echo "$?"` should print `42`. Each invocation gets a
new Linux VM. The file in `/tmp` disappears with the session.

| Input | Effect |
| --- | --- |
| Ctrl+C | Interrupt the foreground command in Linux |
| Ctrl+Z, then `jobs` and `fg` | Suspend a foreground job, inspect it and bring it back |
| Ctrl+D at an empty prompt or `exit` | Exit the shell and wait for cleanup |
| Ctrl+] | Abort the VM locally and return a failure |
| Resize the Mac terminal | Update the size of the Linux PTY |

Use a foreground terminal with input and output attached. The default
`run -it alpine sh` invocation runs as UID and GID
65532 with a read-only root and private `/tmp`. The guest has no network
adapter, shared host directory or forwarded credentials. Keep secrets out
of the session. The CLI does not save a transcript. Your terminal may
retain scrollback.

The terminal combines stdout and stderr. Output is live and untrusted.
The Mac permits printable text and a small set of line-editing controls.
Clipboard writes, device queries and other terminal commands are filtered.
Expect a simple shell with `TERM=dumb`. Full-screen applications, remote
attach, reconnect and persistent sessions are outside the trial.

The shell gets up to **10 minutes**, **256 KiB of keyboard input** and
**1 MiB of PTY output**, including echoed input. A stalled input channel
or oversized paste can abort the session. Timeout returns 124 and output
overflow returns 125. The regular file size limit also applies inside
`/tmp`. See the [interactive trial](results/terminal.md) and
[ADR 0018 proposal](https://github.com/TrustCodeX/skifflet/pull/17).

## Install curl in a disposable shell

Opt into the package profile from a Mac terminal. Use the short name
after setting `PATH` as above, or call `./target/skifflet` directly.

```sh
skifflet run --network=alpine -it alpine sh
```

Wait for `skifflet[apk]:/#`. Run these commands **inside Alpine**.

```sh
apk add curl
apk info -e curl
curl --version
curl -fsS http://127.0.0.1:18080/example | grep -o 'Example Domain' | head -1
exit
```

The last request should print `Example Domain`. The HTTP address belongs
to the private loopback interface of the container. Each GET on `/example`
asks the Mac to fetch `https://example.com/` over HTTPS. The Mac checks
the TLS certificate. Direct connections from the shell to the internet
or a LAN have no route. Public DNS inside the shell, arbitrary packages,
general web browsing and port publishing are outside this trial.

| Setting | Default shell | `--network=alpine` |
| --- | --- | --- |
| UID and GID in the container | 65532 | 0 |
| Root filesystem | Read-only | Disposable, with writable package directories |
| Regular file limit | 32,769 bytes | 8 MiB |
| Network access | Offline | Loopback mirror for curl packages and one test page |
| On exit | Discard session | Discard session, including the installation |

Both modes use the same pinned ARM64 Alpine image, PTY controls,
ten-minute runtime deadline, half-CPU quota, 64 MiB workload memory
limit and 32-task ceiling. Never run the Mac CLI with sudo. The package
mode accepts only the exact flag and command combination above.

The [guest mirror](egress.py) exposes the v3.25 main ARM64 index and
the packages needed by curl. The image's own apk checks signatures.
A session-scoped Virtio socket connects the mirror to the
[Mac gateway](Egress.swift). For each allowed object the gateway runs
the macOS system `/usr/bin/curl` with a fixed HTTPS destination, a
checked public IPv4 address and no inherited environment or curl
configuration. The curl you install and run inside Alpine is an
independent Linux executable.

The gateway permits up to 48 requests and 16 MiB of successful response
bodies per VM. Each package or index is limited to 2 MiB and the test
page to 64 KiB. The gateway rejects redirects. A denied local path
returns 403. A failed upstream request returns 502. If installation
fails, check host IPv4 and HTTPS connectivity, repository availability
and the [trial limits](results/egress.md). Version and dependency changes
in the upstream index may require review. Do not disable signature checks.

## Run a batch command

Use `run alpine COMMAND [ARG ...]` or `run busybox COMMAND [ARG ...]`.
The names select [pinned](images.json) Linux ARM64 v8 manifests for
[Alpine](https://hub.docker.com/_/alpine) 3.25.1 and
[BusyBox](https://hub.docker.com/_/busybox) 1.38.0-glibc. Tags, other
repositories and interactive input are outside these batch commands.
Ctrl+C aborts a batch run.

The CLI passes arguments literally. Give an executable name or its full
path in the image's `PATH`. Use `sh -c` for pipes and redirects. Single
quotes around a script keep your Mac shell from expanding Linux variables
and command substitutions. Keep secrets out of arguments. They can appear
in shell history, the process list and the private temporary boot archive.
Each request allows up to 64 strings including the command and 16 KiB of
encoded JSON. Neither the argument list nor output enters the image cache.

```sh
./target/skifflet-mac run busybox printf '<%s>\n' 'two words' '$HOME'
./target/skifflet-mac run alpine sh -c 'echo result; echo warning >&2; exit 42'
echo "$?"
```

Each run has an offline guest, UID and GID 65532, a read-only root and
8 MiB of private scratch at `/tmp`. Use `id` for the numeric identity.
The images have no account name for this UID. The workload gets half a
CPU, 64 MiB and 32 tasks. The six-second runtime limit excludes pulling,
boot and shutdown. The service has up to five seconds to stop.

The CLI waits for verified cleanup and poweroff before writing stdout and
stderr separately. Redirected streams preserve bytes. A terminal receives
UTF-8 with control characters escaped except tabs and newlines. Ordering
between the two streams is lost. Pull progress goes to stderr. The first
32 KiB of each stream are retained. A 32,769-byte file size limit also
applies to regular scratch files.

| Outcome | CLI status |
| --- | --- |
| Process exits | Same code as the process |
| Process killed by a signal | 128 plus signal number |
| Runtime expired | 124 |
| Output limit exceeded | 125 |
| Command absent from the image | 127 |

The CLI adds a diagnostic for these special outcomes. A program can
also exit with the same number. See the [command trial report](results/commands.md)
and [ADR 0017 proposal](https://github.com/TrustCodeX/skifflet/pull/15).

## Download and cache

The [host client](Hub.swift) downloads the reviewed ARM64 v8 manifest,
configuration and compressed layer on first use. This requires a writable
build directory and HTTPS access to Docker Hub and its blob CDN. Only an
anonymous, repository-scoped bearer token is requested. The client never
reads Docker credentials. It strips authorization on the allowed HTTPS
redirect. The host caches the three public objects together in
`<name>-<manifest digest>.oci` beside the executable. This is a
private cache format. Each run checks every length and SHA-256. If that
file is damaged, move it aside to request a fresh download.

The [command importer](commands.py) verifies the pinned objects, OCI
descriptors, configuration and uncompressed layer digest inside Linux.
It checks archive members before writing files, then hard links, then
symlinks. The [Rust verifier](command.rs) checks the image binary, request
and OCI policy before Youki prepares the process.

## Run the official hello-world image

`run hello-world` prints the verified journal output of the
[official application](https://hub.docker.com/_/hello-world), beginning
with `Hello from Docker!`. Its text describes Docker installation steps.
Skifflet actually starts `/hello` through embedded Youki under systemd.
The final line reports status and cleanup after guest shutdown.

The client appends the validated objects to a temporary copy of the
initial RAM disk under one fixed path. The [guest importer](hub.py)
verifies the OCI descriptors, platform, exact command and working directory,
compressed layer, uncompressed DiffID and single regular executable.
Only `/hello` is written into the read-only bundle alongside the empty
mount points. The operator profile supplies the environment and security
policy. The Rust launcher independently checks the binary and runtime
configuration. The guest stays offline even on the first run.

The [ADR 0016 profile](../../docs/adr/0016-pinned-hub-image.md) accepts
only the original `/hello` command without arguments.
See the [Hub trial report](results/hello-world.md) for digests and limits.

## Run the offline smoke test

`smoke` starts a fresh VM, executes the following plan and prints the
checks after shutdown. This path never contacts a registry.

| Invocation | Expected outcome |
| --- | --- |
| Short job | Normal exit 0, both journal markers |
| Failing job | Application exit 42, both markers and the matching manager result |
| Service | Catch SIGTERM and exit 0 with both markers |

There is no persistent VM, background daemon, TCP listener, guest login or catalog.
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
python3 -B -m unittest -v test_session test_hub.Admission test_commands.Admission test_terminal.Admission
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
   with two virtual CPUs, 1 GiB RAM, entropy and one serial port. Only
   the interactive invocation enables input on that port.
   It supplies no disk, network adapter or shared directory. Only the
   package mode adds a Virtio socket device for the restricted gateway.
2. [Early init](init) builds a 512 MiB memory-backed root and switches
   to Debian's systemd as PID 1. A [one-shot unit](session.service)
   runs the [guest observer](guest.py). The guest checks the platform,
   cgroup controllers, journal, idle identity, input digests and seccomp
   policy. The only network interface is loopback.
3. The observer runs the [stage 1 driver](../stage1/run.py). The existing
   safeguards apply before release, including separate namespaces, the
   selected profile's UID and GID, empty capabilities, per-workload limits
   and verified ownership.
   The [smoke auditor](../stage1/audit.py) checks distinct manager and
   reserved Instance IDs and both log streams. The hello-world path checks
   a fixed journal transcript. Batch commands write to separate bounded
   files. The [guest relay](shell.py) receives a PTY master from Youki
   for the interactive shell. Every executed command requires the result from
   `.control`, collection and runtime deletion.
4. The guest emits a fixed sequence of versioned records and powers off.
   The host checks record order and contents and requires a normal VM
   stop. Batch reports are limited to 256 KiB, with a 75-second VM
   deadline and a 45-second observer deadline. The [interactive client](Terminal.swift)
   validates a sequence of Base64 frames with byte offsets, separately
   limits diagnostics to 256 KiB and allows up to 75 seconds to attach.
   Its observer deadline is 645 seconds and its outer deadline is 675 seconds.

`self-test` checks serial parsing and host download policy without booting Linux.
[test_session.py](test_session.py) also tests altered images, interrupted
ownership and five complete boots. Run it while other VM activity is
stable, since it checks differences in the host VM process list.

To include public downloads, verified cache replay, tampering and
the command trials in isolated copies, run

```sh
SKIFFLET_HUB_TEST=1 python3 -B -m unittest -v test_hub test_session test_commands
```

Run the [interactive tests](test_terminal.py) separately. They allocate
their own controlling terminals, run the shell with the reviewed Alpine
cache or pull the image if needed, and compare terminal settings before
and after the CLI exits. Keep unrelated VM activity stable during the test.

```sh
SKIFFLET_TTY_TEST=1 python3 -B -m unittest -v test_terminal
```

Run the [package tests](test_egress.py) with access to the two public
HTTPS destinations. They include an actual install in a fresh guest,
a second boot and a regression check of the offline shell.

```sh
SKIFFLET_EGRESS_TEST=1 python3 -B -m unittest -v test_egress
```
