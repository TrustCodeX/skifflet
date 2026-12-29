# Linux 0.2.0-dev.1 · OCI trial results

Two runs used the same preview binaries and separate fresh ledgers in
one disposable Debian 13.8 amd64 VM. No guest reboot occurred. The
second run added explicit checks for the VM profile and the recorded
timeout. Both ledgers were independently inspected after shutdown.
Earlier development pilots are excluded from the counts below.

## Inputs

- Linux 6.12, systemd 257, libseccomp 2.6.0, cgroup v2, four virtual CPUs,
  8 GiB RAM. Rust 1.100.0 cross-build for x86_64-unknown-linux-gnu,
  release profile, locked dependencies and embedded libcontainer 0.9.0.
- [Pinned image manifests and prepared root hashes](../../crates/engine/images.json).
  Public Docker Hub retrieval and offline preparation produced the same
  two roots. Neither the operator's registry credentials nor the anonymous
  pull token entered the workload.
- Engine SHA-256 `e000c01a1258e7a7b6f3091b7d5de3e6dff0af549951d30f268e28fd884207c8`.
- CLI SHA-256 `812fab1af7e325e8ca70fc94788ca7bb4691c3630a617d103f4f03abd4a2af3b`.

## Observations per run

| Check | Observed in both runs |
| --- | --- |
| Discovery and admission | Negotiated the experimental version. Rejected an incompatible offer, a changed version, duplicate and unknown fields, a mutable tag, a shell command and an invalid key. No attempts from these inputs. |
| Live Alpine sleep | Observed UID 65532, zero effective capabilities, seccomp filtering, no new privileges, a read-only root and a separate network namespace with no external interface. |
| Overlap | Started hello-world while Alpine slept. The log included `Hello from Docker!` and the job exited 0. |
| Controller restart | Same engine identity, boot, live PID and Instance. Replaying the original start returned the same invocation. The eight-second sleep exited 0. |
| Alpine identity | The fixed `id -u` command emitted `65532` and exited 0. |
| Lost start reply | Closed the client after sending a request, observed the committed receipt independently, then retried. The same invocation returned Alpine `3.23.8` and exit 0. |
| Conflicts | A changed command under the same key and another start of an occupied Alpine slot both conflicted. |
| Explicit stop | The second sleep remained alive through the stop deadline. systemd used SIGKILL. The result retained `killed`, `KILL`, `timeout` and a null exit code. |
| Final audit | Five resolved and cleaned attempts, eleven mutation receipts, SQLite integrity OK, empty runtime directories and no remaining workload cgroups, services or deadline timers. |

Across the two runs, eight jobs exited 0 and two explicit stops required
force. All ten launch records contained the verified cgroup limits of
64 MiB, 32 tasks and 50000/100000 CPU time. An additional check after
reopening the final ledger confirmed that an unprivileged local process
could not connect to the private socket. The controller was then stopped.

## Limits

The forced stops are a lifecycle limitation. The manager reported a
timeout while stopping BusyBox sleep. These results do not establish
graceful signal handling for arbitrary images. Revisit PID 1 behavior
and the stop budget before broadening the workload profile.

Only the two reviewed roots and commands in the [trial guide](README.md)
were exercised. There was no general registry or layered filesystem
test, production workload, distributed catalog validation, performance
comparison or platform release. The CLI received a bounded journal tail.
No claim is made about complete log delivery.
