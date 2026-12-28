# ADR 0017 · Run bounded commands in reviewed Alpine and BusyBox images

**Status** Proposed · **Date** 2026-12-27

## Context

[ADR 0016](0016-pinned-hub-image.md) admits one static program with a
known transcript. A shell adds child processes, dynamic libraries, links
in the root filesystem and output chosen by the caller. A command must
never select the host's shell, a service property or a path on the Mac.

## Decision under review

Extend the [disposable Mac guest](0015-macos-linux-guest.md) with two
fixed public Linux ARM64 v8 profiles. The command name selects one of
these reviewed manifest digests. Tags and other images stay out of scope.

| Image | Reviewed version | SHA-256 of the OCI manifest |
| --- | --- | --- |
| [alpine](https://hub.docker.com/_/alpine) | 3.25.1 | `b5ac4df5e99669dffdfe70f57cf3002dc86c84de66424814811c8c035428ed4a` |
| [busybox](https://hub.docker.com/_/busybox) | 1.38.0-glibc | `5516c7597abcdb5e2e266dc8a8a7347621cd98a74be46e9006b9f3626f8cf83b` |

- Reuse the anonymous, bounded, digest-checked pull and local cache. Only
  image objects are cached. Transport the operator's arguments separately
  as bounded JSON in a private temporary RAM disk. Never interpolate them
  into a host shell, kernel command line or service-manager request.
- Only the offline guest may unpack the single [OCI layer](https://github.com/opencontainers/image-spec/blob/v1.1.1/layer.md).
  Check the platform, configuration, descriptors and uncompressed digest.
  Reject path traversal, duplicate names, link parents and special files.
  Create files before links. Hard links may refer only to regular members.
  Preserve image symlinks without following them during extraction.
- Require an explicit command. Resolve it inside the image. Keep stdin
  closed to input, with no terminal. Shell syntax requires an explicit
  shell such as `sh -c`. Do not use credentials or secrets in arguments.
- Keep [ADR 0006](0006-isolation.md) and extend the ARM64 seccomp allowlist
  for dynamic loading, file operations and bounded shell processes.
  Capture stdout and stderr in separate private guest files. Set a
  32,769-byte regular file size limit to detect overflow. This also
  limits each scratch file.
- Permit only the devices listed in ADR 0006. The original read-only
  remount also applies `nodev`, which prevents shell redirection to
  `/dev/null`. For command profiles, require a private, root-owned
  `0555` device directory with `nosuid,noexec`. Check the device set,
  permissions and allowed device numbers before release. Reject device
  creation. Keep the original remount for the other profiles.
- Require UID and GID 65532, no capabilities, no new privileges, a read-only
  root and private scratch. Preserve the half-CPU, 64 MiB and 32-task
  workload limits. Keep the six-second service runtime deadline and
  bounded shutdown. No guest network adapter, host directories, persistent
  volumes, forwarded environment or credentials.
- Limit each output stream to 32 KiB. Frame the two streams as encoded
  data, separate from supervisor status. Require matching invocation,
  handoff, manager result, collection, runtime cleanup and guest poweroff
  before displaying output. Protect the terminal from control sequences.
  Return the application exit code. Report timeout and overflow explicitly.

## Alternatives and consequences

A fixed list of allowed commands would preclude ordinary shell scripts.
A general image loader would add mutable tags, layer ordering, whiteouts
and unreviewed code. A terminal or live stream would require flow control,
cancellation and a different trust boundary. The proposed trial can
exercise short scripts and pipelines. Output becomes visible after exit.

## Validation and rejection criteria

Test cold pulls, verified cache reuse, each image's identity, literal
arguments, pipes, private scratch, denied writes, standard error and
nonzero exits. Check missing commands, timeouts, oversized output,
conflicting control text and invalid archive members. Recheck the original
smoke and hello-world paths. Reject an extra privilege, output interpreted
as status, a leaked VM, an unverified exit or a silent fallback.

## Outcome

Open for review. The [command trial](../../experiments/macos/results/commands.md)
ran Alpine and BusyBox commands in separate offline guests, including a
shell pipeline. Its six-second runtime cap remains a batch constraint.
[Interactive sessions](0018-macos-interactive-shell.md) and the
[Linux startup deadline](0021-startup-cancellation-and-deadline.md)
address different lifetimes.
