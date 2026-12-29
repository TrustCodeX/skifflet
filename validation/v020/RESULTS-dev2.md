# Linux 0.2.0-dev.2 · Local pulls and PID 1

One complete run of [both driver phases](trial.py) in a disposable Debian
13.8 amd64 VM. The [previous build](RESULTS.md) needed SIGKILL on both
explicit stops. This build recorded **three handled stops in three attempts**
for the reviewed Alpine sleep. These observations do not establish a
success rate for other applications or stop timings.

## Method and observations

| Check | Observation |
| --- | --- |
| Empty store | No images listed. A start without a local image requested an explicit pull. Mutable tag and mismatched digest rejected. |
| Registry | Retrieved the two [pinned manifests](../../crates/engine/images.json), configurations and layers from Docker Hub. A second request shared the pending Alpine pull ID. `ps` responded during the pull. A mismatched poll ID returned `unknown`. |
| Network boundary | Temporary HTTPS access for the worker UID to the token, registry and blob hosts only. Static names were scoped to the transient service. Checked the original firewall ruleset hash before starting the offline phase. |
| Storage | The store occupied about 13 MiB. After controller restart with egress blocked, both qualified digest pulls returned `cached: true`. An unpublished staging directory did not affect inventory. |
| Integrity | Substituted a same-size invalid Alpine manifest in the disposable store. Pull, inventory and start reported `unavailable`. Restored the original file and verified reuse. No attempt was created from the invalid content. |
| Isolation | Observed the init as namespace PID 1 and BusyBox as PID 2 in the same cgroup. Both ran as UID 65532 with no effective capabilities, no new privileges and seccomp filtering. The root was read-only and the network namespace had no external interface. Each invocation recorded half a CPU, 64 MiB and 32 tasks. |
| Overlap and recovery | hello-world printed its greeting while Alpine slept. After restarting only the controller, the engine session, Instance and both live PIDs matched. The original start receipt replayed. Init reaped a natural exit 0. |
| Direct execution | Alpine reported UID 65532 and release 3.23.8. Closing a client before reading its start reply and retrying the key returned the same invocation. Changed input and occupied-slot starts conflicted. |
| Three early stops | Each stop recorded a caught TERM disposition, a forwarding line and a reaped signal 15, in order. Both PIDs disappeared. The main process was the namespace init. systemd reported success, exit 0, with no timeout or SIGKILL. |
| Final audit | Seven attempts resolved and cleaned, seventeen receipts, SQLite integrity OK. Empty runtime directories, no workload cgroups, deadline timers, services or processes under the two trial UIDs. Controller stopped. Temporary host mappings removed and firewall hash verified again. |

A handled stop is evidenced by the two lines below **and** the main-process
result. BusyBox terminated by signal. The zero exit belongs to init.

```text
skifflet-init forwarded signal=15
skifflet-init reaped signal=15
```

## Build and qualifications

Linux 6.12, systemd 257, libseccomp 2.6.0, cgroup v2, Rust 1.100.0.
Release cross-build for GNU x86_64 Linux with a separate static musl init.
All 10 workspace tests and 11 legacy alpha tests passed on the guest.
The 26 Python tests ran on the build host. No guest reboot or release.

| Executable | SHA-256 |
| --- | --- |
| CLI | `e0b9f052169d8463136604925bd19c1ae17874b2c45220da378ce055dd6aecfb` |
| Engine | `b68d63a2ac5c0945d89705b59706ffc9a8623f44580b5043cb1bc514f5eed937` |
| Init | `3e5f9cd4ea04ab8b49d1634ccc7b6cc88e9a9e3ca1dfa60476fc9fa48d9d7100` |

Earlier pilots are excluded. A hard link from the installation into a
bundle failed with `EXDEV` across systemd mount boundaries. The engine now
copies, syncs and verifies the small init inside the sleep bundle. A later
driver assertion inferred process type from the request key and stopped
after the first handled stop. The corrected driver checks the expected
process type explicitly and ran from an empty store and ledger.

The forced-stop deadline remains in place. This run did not induce a hung
init, cut power during a rename, or qualify arbitrary images or commands.
