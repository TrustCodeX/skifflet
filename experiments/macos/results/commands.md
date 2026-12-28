# Command trial · Alpine and BusyBox on Apple silicon

On 2026-12-27 the [Mac CLI](../README.md) ran commands from two official
Docker Hub images in separate offline Linux ARM64 guests. Each cold run
used an empty test directory. The CLI fetched the platform manifest,
configuration and one compressed layer anonymously. It verified the cache
again before each replay. Docker was used to build the guest. The tests
set `DOCKER_HOST` to a disabled socket for each application run.

## Reproduce

From `experiments/macos` after [building](../README.md#build-from-source),
run

```sh
./target/skifflet-mac run alpine sh -c 'echo "Alpine $(cat /etc/alpine-release)"; uname -m; id'
./target/skifflet-mac run busybox sh -c 'busybox | head -1; echo hello | tr a-z A-Z'
SKIFFLET_HUB_TEST=1 python3 -B -m unittest -v test_hub test_session test_commands
```

Alpine reported `3.25.1`, `aarch64` and `uid=65532 gid=65532`.
BusyBox reported `v1.38.0`. The pipeline printed `HELLO`. The host
waited for the observer's cleanup record and normal VM poweroff before
displaying the application output.

## Evidence

All 16 tests passed, including the [new command cases](../test_commands.py),
the original [Hub checks](../test_hub.py) and the [session tests](../test_session.py).
The following observations include additional manual probes on the same build.

| Probe | Observed result |
| --- | --- |
| Literal arguments and shell scripts | Empty strings, spaces, Unicode, dollar signs and command substitution text survived as data. Only the explicitly invoked guest shell interpreted the script. |
| Output and status | A literal `SKIFFLET/1 FAIL`, a blank line and an unterminated string arrived on stdout. A separate stderr string arrived intact. The CLI returned 42. |
| Files and identity | `/tmp` accepted a write. The next guest saw no file. Writes under `/etc` and creation under `/dev` failed. Effective capabilities were empty, no-new-privileges was set and seccomp was active. |
| Boundaries | A missing executable returned 127. A 15-second sleep hit the six-second runtime limit and returned 124. A command could write exactly 32 KiB of zeros to each stream at once. Exceeding either limit returned 125 with a diagnostic. |
| Terminal | A pseudoterminal received visible escapes in place of ANSI control bytes. Redirected binary output retained zero bytes. |
| Rejection | Unsupported images, tags, missing commands and oversized requests were rejected before pulling. A changed cached layer failed verification. Archive tests rejected traversal, link parents, duplicate names, whiteouts and special files. |
| Regression | The hello-world pull and replay, modified boot inputs, interrupted boot and five consecutive smoke sessions passed. The additional command probes left no extra VM process. |

## What changed in the guest

The [image lock](../images.json) records exact digests and sizes.
The [importer](../commands.py) limits each uncompressed tar to 12 MiB
and 1,024 entries. Alpine relies on symlinks. BusyBox has many applets
hard-linked to a single regular file. The guest checks every parent
directory before materializing files and links. Only the two reviewed
layouts were exercised. A digest pins bytes without establishing trust
in arbitrary publishers.

The [command policy](../command-policy.json) permits dynamic loading,
pipes and restricted process creation. The guest observer checks the
workload's 64 MiB memory limit, 32-task ceiling and half-CPU quota before
release. The application writes to separate private files. Its file size
limit allows one extra byte so the observer can detect overflow.

An initial run failed to open `/dev/null` despite its mode of `0666`.
Youki's `readonlyPaths` remount applied `nodev` to `/dev`. The command
profile uses a private `nosuid,noexec` tmpfs with a root-owned `0555`
directory. The observer checks the exact device set and the device numbers
and modes of `null`, `zero` and `urandom`. The other three nodes have mode
`0000`. Redirection to `/dev/null` and reads from `/dev/zero` succeeded.
Opening `/dev/full` failed. The fixture and hello-world profiles keep
their original read-only remount.

## Build identification and limits

The trial used macOS 27.0.1, Debian 13, Linux 6.12.122, systemd 257.13
and embedded Youki `libcontainer` 0.9.0. The following SHA-256 values
identify this local build. Archive timestamps may vary across builds.

| Input | SHA-256 |
| --- | --- |
| Linux kernel | `e1d28f9ee80d90d3ced63d09ab184607db428608e716b85609dc52b5ae7edef0` |
| Guest initramfs | `12a53b792b87c088f505498b19ff1802a2a23a25d828da9c9597c1dc2f9a51cc` |
| Rust launcher | `8e83422b1482d04cda9caec064e5f37b8c0c5673da14e2561dec9c75a03c945a` |

The [ADR 0017 proposal](https://github.com/TrustCodeX/skifflet/pull/15)
covers short, non-interactive commands. The syscall policy may reject
some applets. The result does not qualify untrusted commands, general
image support, long-running services or the amd64 host cost experiment.
