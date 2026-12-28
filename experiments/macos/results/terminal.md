# Interactive terminal trial · Alpine on Apple silicon

On 2026-12-27 the [Mac CLI](../README.md#interactive-alpine-shell) opened
a local shell inside the pinned Alpine 3.25.1 ARM64 image. The shell
reported `/dev/pts/0`, `aarch64` and `uid=65532 gid=65532`. Individual
commands ran in the same session until the shell exited. Each new
invocation booted another offline guest.

## Reproduce

Build the CLI from `experiments/macos`. The first invocation needs the
reviewed Alpine cache or anonymous Docker Hub access on the Mac.

```sh
./target/skifflet run -it alpine sh
```

At the prompt, run `tty`, `stty size` and `id`. Resize the window and
repeat `stty size`. Run `sleep 60` and interrupt it with Ctrl+C.
Run `exit 42`, then check `echo "$?"` at the Mac prompt. To exercise
the terminal regression suite on disposable pseudoterminals, run

```sh
SKIFFLET_TTY_TEST=1 python3 -B -m unittest -v test_terminal
```

## Observations

| Probe | Result |
| --- | --- |
| Attach and resize | The shell saw 28 rows by 110 columns, then 35 by 123 after a host window change. |
| Shell state | A pipeline uppercased text. A file written under `/tmp` survived Ctrl+C and disappeared on the next boot. The host-only test variable was absent. |
| Foreground control | Ctrl+C interrupted `sleep` and returned to the Linux prompt. A manual Ctrl+Z suspended a job. `jobs` listed it and `fg` resumed it. Backspace edited a command. |
| Protocol | A literal `SKIFFLET/1 FAIL` printed as application data. The CLI ignored clipboard and cursor-position requests. An explicit exit returned 42. |
| Exit and cancellation | Ctrl+D at a fresh prompt returned 0. Ctrl+] and termination of the owner returned a failure. The test compared terminal settings before and after each invocation and saw no extra VM process remain. |
| Output bound | Continuous `yes` output reached the 1 MiB limit and the CLI returned 125. |
| Runtime bound | An idle shell reached the ten-minute service deadline. The CLI printed a timeout diagnostic and returned 124 after 606 seconds of wall time including startup and teardown. |
| Rejection | Piped input, unsupported interactive image and command combinations, invalid sizes and malformed input frames failed. A split size frame and multiple input frames decoded correctly. |

The deadline probe started on the first working build. The final build
kept the same guest runtime policy and added tighter host deadlines for
attachment and shutdown. The nine terminal tests and all 16 earlier Mac
tests passed on the final build.

## Ownership and isolation

The [launcher](../command.rs) validates the fixed `sh` request,
`/bin/sh` resolution and expected OCI policy. The terminal profile adds
`setpgid` for job control and one private `devpts` instance with a
single PTY. A private socket in the guest transfers the master from
Youki to the [relay](../shell.py). The relay checks the peer, descriptor
type and matching slave on all three standard descriptors before release.
The shell inherits the slave. Neither the Mac nor the workload receives
the other end of that guest management socket.

The [Mac terminal client](../Terminal.swift) enters raw mode after the
guest requests attachment. It sends size and input records, applies
a 256 KiB input limit, checks byte offsets and filters PTY data before
display. Standard output and error share the terminal. Supervisor records
use separate frame types on the same virtual serial port. The Mac accepts
a shell result only after the guest checks the manager result, collects
the unit, deletes runtime state and powers off normally.

The VM retains two virtual CPUs, 1 GiB RAM and a memory-backed Linux root.
The shell retains its half-CPU, 64 MiB and 32-task limits, read-only root,
8 MiB scratch and 32,769-byte regular file size limit. The image cache
contains no session input. The guest has no host shares, network adapter,
persistent disk or forwarded credentials.

## Build and scope

The final local build used Linux 6.12.122, systemd 257.13 and embedded
Youki `libcontainer` 0.9.0. SHA-256 values identify this build only.
Archive timestamps can differ on the next build.

| Artifact | SHA-256 |
| --- | --- |
| Kernel | `e1d28f9ee80d90d3ced63d09ab184607db428608e716b85609dc52b5ae7edef0` |
| Guest initramfs | `9cb1aadb0bbb5fcef0bf129a70ea46b8b0ee741aec7713f21103155ee19359b4` |
| Rust launcher | `4290991d5ac74bd129d85615b62f87713292f648f050aee90e612ea1d295eb62` |

The [proposal](https://github.com/TrustCodeX/skifflet/pull/17) covers a
local, non-root Alpine shell. Full-screen programs and arbitrary terminal
features remain unqualified. The host cannot run cleanup handlers after
an uncatchable kill. If the local terminal has been left in raw mode,
run `stty sane` in that terminal. These observations are separate from
the amd64 host cost experiment.
