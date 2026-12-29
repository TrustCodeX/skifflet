# ADR 0015 · Run the Linux experiment in a disposable guest on Apple silicon

**Status** Proposed · **Date** 2026-12-27

## Context

A developer on a Mac should be able to test the [OCI handoff](0003-runtime-boundary.md)
locally. The proposed launcher relies on Linux namespaces, pidfds, a
[delegated cgroup v2 subtree](0012-cgroup-ownership.md) and systemd
notification semantics. Replacing each of these on the host would change
the experiment. The [reference guest](0010-host-compatibility.md) remains
Debian amd64. Apple silicon introduces a separate ARM64 compatibility
question and a second lifecycle boundary.

## Decision under review

Use a native, unprivileged command on an Apple silicon Mac to own **one
disposable Linux ARM64 VM per test session**. Multiple invocations share
that boot. Use Apple's [Virtualization framework](https://developer.apple.com/documentation/virtualization)
and [Linux boot loader](https://developer.apple.com/documentation/virtualization/vzlinuxbootloader).
Keep the host adapter small. The guest runs the same Rust launcher,
embedded Youki and systemd ownership sequence as the Linux trial. A
macOS process ID identifies neither a workload nor a Linux Instance.

- Boot a reviewed kernel and matching memory-backed guest image. Verify
  their digests before launch. Give the guest a bounded CPU and memory
  budget. Attach no network adapter, writable host disk, shared directory,
  clipboard, forwarded agent or credential. Use a one-way serial stream
  for bounded, validated results. Do not install a daemon or open a control
  socket on the Mac.
- Apply [ADR 0006](0006-isolation.md) inside the guest. Use native ARM64
  binaries and a reviewed architecture-specific seccomp policy. Reject
  missing capabilities. Keep the original amd64 profile and its evidence
  separate. Accept only the project's fixed [fixtures](0002-workload-boundary.md).
- Linux PID 1 owns supervision. The guest checks the original invocation,
  Instance evidence, process identity, both output streams, exit and
  cleanup. The host reports success only after receiving the complete
  expected sequence and observing guest shutdown. Missing or malformed
  evidence, an interrupted boot or a deadline expiry fails the run.
  Never infer workload success from VM state alone.
- The guest has no persistent identity or recovery contract across boots.
  Closing the owner ends the session. No catalog, remote reporting, image
  import, arbitrary command, port publication or host volumes are in scope.
  Revisit storage, authentication and lifecycle before adding interactive
  development sessions.

### Keep disposable sessions independent

The [persistent Mac profile](0035-persistent-macos-vm.md) would move VM
ownership to a per-user manager. Its disk, identity, guest channel,
[shared paths](0027-volumes-and-bind-mounts.md) and
[port forwarding](0028-networking-and-ports.md) require separate review.
Never attach that profile's disk or grants to this experiment. A failed
persistent boot must not silently fall back to an empty disposable guest.

Keep the existing smoke and opt-in session results reproducible without
a running manager or [Desktop](0036-native-desktop.md). Qualify any future
[Compose behavior](0038-docker-conformance.md) on the persistent profile
with its own ARM64 images and host observations.

## Alternatives and consequences

A remote Linux host preserves the amd64 environment but requires a live
connection. Apple's [Containerization framework](https://github.com/apple/containerization)
offers a VM per container. That changes the sharing of PID 1 and accounting
across workloads that we want to exercise. One session VM amortizes boot
cost across the fixtures and gives them a common failure domain. A guest
failure can end every workload in it. Reverting to the existing Linux
experiment requires no data migration.

## Validation and rejection criteria

Verify the host entitlement and virtualization support. Boot without
networking or host shares. Confirm native ARM64, Linux PID 1, unified
delegation, isolation and the fixed bundle digest. Require distinct
invocations for exits 0 and 42 and a handled SIGTERM in the same guest.
Check the result writer, journal markers and absence of leftover units,
processes and runtime state. Reject modified inputs before boot. Exercise
incomplete reports and verify VM termination.

Record guest and host versions and publish only sanitized evidence.
Do not use these observations in the [stage 5 comparison](0007-evaluation.md#stage-5--measure-the-whole-host).
An ARM64 smoke run cannot qualify an amd64 reference host, prove sustained
recovery or establish production readiness.

## Outcome

Open for review. The [original series](../../experiments/macos/results/README.md)
completed five boots and 15 invocations with verified results and cleanup.
ADRs 0016–0019 describe separate opt-in profiles. Keep their evidence and
session lifetimes separate from the [Linux alpha](0024-alpha-release-criteria.md).
