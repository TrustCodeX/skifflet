# ADR 0032 · Persist the engine ledger on an approved Paçoca Live VM

**Status** Proposed · **Date** 2026-12-28

## Context

The [Paçoca installation test](../../packaging/deb/PACOCA.md) demonstrated
that the Live overlay loses the executable and ledger on reboot. It also
exposed a signature failure when the guest clock lagged the repository.
[ADR 0031](0031-linux-alpha-package.md) pins the runtime profile and keeps
installation separate from service activation. A fresh Live session must
recover the same evidence without silently creating a second ledger.

## Decision under review

Give the Paçoca provisioner responsibility for three steps on the Live
amd64 VM profile.

1. Verify the clock before fetching signed indexes. Bound any initial
   correction, reject ambiguous samples and preserve TLS, APT signature
   and expiry checks. Clock failure must remain visible.
2. Require an approved package plan and separate local storage consent.
   The plan selects the package by name. The media selects an existing
   dedicated ext4 volume by filesystem UUID. Keep device paths, package
   sources, versions and start commands outside the remote plan.
3. Fetch the reviewed public beta from an isolated APT source. Verify
   the exact archive digest from the [qualification](../../packaging/deb/RESULTS.md)
   before installation. Keep other packages on their original channels.
   Check the installed executable, preflight and mount before reporting
   success. Repeat installation into RAM on each Live boot.

Keep the entire private state directory on the selected volume. Never
format a disk, migrate a ledger or fall back to the overlay during
provisioning. Refuse a missing, ambiguous or unrecognized volume. Block
the service if its mount is unavailable. The service socket, enrollment
ticket and profile receipt remain transient. Service activation remains
manual. A result saved by the engine may survive even when journal output
does not. No running process is expected to survive a reboot.

### Respect the hard-link requirement in alpha 1

The [bundle builder](../../experiments/stage9/src/host.rs) creates a
hard link from a fixed input into each OCI bundle. Mounting only the
state directory on ext4 caused a cross-device link failure. The existing
doctor command passed, but the attempt had an unknown result before
OCI creation. Preserve that evidence. Require a real hard-link probe
before reporting successful provisioning.

For this release, stage only verified copies of the three fixed inputs
on the selected volume. In a private controller mount namespace, use
a read-only OverlayFS view of the library directory to direct fixture
lookup to these copies. Keep the executable, operator CLI and isolated
reader on the original Live package. Check the volume and fixture
digests on controller startup. Reject a missing mount even after a
successful installation. Revisit this adapter if a future engine can
safely assemble bundles across filesystems.

## Alternatives and consequences

Persisting the entire overlay also persists unrelated files and changes
the trust boundary of the Live system. A remote disk selector could
target storage the local operator never chose. A dedicated volume adds a
preparation step and must stay paired with one trusted VM. Its UUID identifies the volume. It cannot
authenticate the contents. Protect the volume like the host.
Keep the original package and volume together for recovery. Withdraw the
profile and shut down cleanly before detaching the disk. An offline Live
boot cannot reinstall the package.

## Validation and rejection criteria

In a disposable VM, exercise the real provisioner with a simulated
approval. Check refusal without the selected disk. Install the pinned
archive through the public repository, run a fixed offline job exiting
42, clean it up and stop the controller. Reboot and require the original
invocation and result after fresh installation. Reject a silent backend
switch, an unverified archive, lost evidence or duplicate execution.
This does not qualify production enrollment, arbitrary workloads,
automatic scheduling, physical hosts or ARM64.

## Outcome

Open for review. A three-boot test on an isolated 4 vCPU, 8 GiB Live VM
used one 4 GiB ext4 volume, a simulated plan and the published beta.
The first boot recorded a new job and exit 42. Without the disk, the
agent refused installation and created no replacement ledger. With the
original volume, the next boot recovered the same ledger digest,
invocation and clean exit 42. The attempt count did not increase.
Manual service startup after unmount failed on both successful boots.
This exercise used a local decision fixture and did not enroll a host.
