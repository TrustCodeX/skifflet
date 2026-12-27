# Stage 1 results · Debian 13 amd64

On 2026-12-27 the launcher transferred supervision of a real OCI init to
PID 1 on one disposable VM. The initial stop policy failed under concurrent
startup. A second policy passed the full series and an additional test
that forced a stop before the launcher's final checkpoint. This evidence
covers a single, cooperative fixture.

| Experiment | Attempts | Matched | Diverged |
| --- | ---: | ---: | ---: |
| [Direct stop, interrupted series](direct-stop.csv) | 148 | 144 | 4 |
| [Bounded stop observer, full series](debian-13-amd64.csv) | 811 | 811 | 0 |
| [Forced overlap, separate series](overlap.csv) | 100 | 100 | 0 |

An initial create-only probe and 11-case smoke test passed before the
interrupted series. The table excludes those 12 exploratory attempts.
The full series includes its own probe and smoke test, then 100 rounds of
eight races, with up to eight concurrent services. CSV ordinals indicate
submission order. The overlap series ran sequentially.

## The failure that changed the experiment

The initial launcher used `KillMode=mixed` and the manager's direct stop
path. The service fixture installed its SIGTERM handler just before its
first two writes. Of 18 stops racing release, 14 produced the expected
exit and both markers. Three wrote both markers but timed out and died by
SIGKILL. One exited 0 with no markers. The run stopped at the first reported
failure. Counting all in-flight attempts from the evidence directories
gave 148 trials. The partial summary alone omitted some completed work.

The four failed attempts each had a persisted manager result. All four
Youki state files still said `running` after the processes had disappeared.
We preserved their state and journal evidence, verified absence of the units,
cgroups and recorded processes, then performed non-forced library cleanup.

The observations are consistent with two windows. A namespace init may
receive a stop before it has installed its handler. A handler that exits
immediately can also interrupt the first writes. Linux documents special
[signal delivery to namespace init](https://man7.org/linux/man-pages/man7/pid_namespaces.7.html)
and [handler reset at exec](https://man7.org/linux/man-pages/man2/execve.2.html).
The interrupted series did not trace the exact instruction at delivery.
A supervisor handoff alone proves neither an application exec nor readiness
to handle a stop.

## What changed

The fixture now installs its signal disposition after both writes. A
[one-shot ExecStop helper](../src/stop.rs) checks the recorded manager,
PID, start time, cgroup, executable identity and SIGTERM disposition before
returning to systemd. It uses a pidfd and a one-second deadline. It never
sends a signal or stays resident. The manager still enforces the stop
timeout. An expired observation is recorded as such.

The two changes were tested together. Their individual contributions remain
unmeasured. The second series kept the original required stop result and
both stream checks.

| Case | Trials | Observed result after collection |
| --- | ---: | --- |
| `probe` | 1 | Cancelled the created, transferred init via pidfd before start. SIGKILL, no markers. |
| `exit0` and `exit42` | 202 | 101 exits of each code. The launcher waited for init exit before voluntarily returning. |
| `after0` and `after42` | 202 | 101 exits of each code with the launcher requesting its own termination immediately after start. |
| `before` and `waiting` | 202 | 101 launcher deaths before creation and 101 after creation before transfer. No markers. |
| `ready` | 101 | The launcher died after transfer and before start. The manager timed out and killed the waiting init. No markers. |
| `stop` | 101 | Both markers and exit 0 in every stop racing release. |
| `term` | 1 | After launcher exit, the fixture caught SIGTERM and exited 0. |
| `force` | 1 | After launcher exit, the fixture ignored SIGTERM. The manager timed out and sent SIGKILL. |

All 404 short jobs preserved the correct exit, including 202 returns of
42. The independent audit found 710 OCI creations and 609 handoffs in the
811 trials. It matched the recorded OCI PID with the waiting child of host
PID 1 and the manager's new main process. All result writers ran in the
manager's `.control` subgroup. The audit rechecked the rendered configuration,
payload, exit evidence and empty runtime directory after collection.

In all 101 regular racing stops the helper found the handler on its first
sample. To test the actual wait, the [overlap harness](../overlap.py) moved
the real stop request ahead of the final observer acknowledgement, waited for
the control process and held release for another 50 ms. The same driver
then released the waiting init. All 100 attempts recorded at least one wait
sample, the caught disposition, both markers and exit 0. This deliberately
adversarial order is a test of signal coordination. A production policy for
cancelling an accepted start remains open.

## Environment and reproducibility

The [procedure](../README.md) lists the policy, arguments and audit steps.
The [reference guest](../../../docs/adr/0010-host-compatibility.md) ran Debian
13.8 amd64, Linux 6.12.122, systemd 257.13, libseccomp 2.6.0-2 and Python
3.13.5. VirtualBox supplied 4 vCPUs, 8 GiB RAM and a 40 GiB ext4 disk. The
guest used unified cgroup v2, no swap and the distribution journal defaults.
The network stayed restricted. The guest used the same base image as
[stage 0](../../stage0/results/README.md#environment-and-inputs).

The build used Rust 1.100.0 and the checked-in lockfile. For this run the
launcher was cross-compiled for `x86_64-unknown-linux-gnu` with Zig 0.14.1
as the C linker targeting `x86_64-linux-gnu.2.36`. It linked against the
guest's libseccomp. The fixture used the static musl target and `rust-lld`.
Other toolchains can produce different binary digests.

| Artifact | SHA-256 |
| --- | --- |
| Initial launcher | `ec146f61dbecb4a3784d3bb490e8084640597de18c5c2be3c5cb53c3d8245ec1` |
| Initial fixture | `858cd33ebd3dd43b92243c9a943f3f1ff87051b49f66f0f13bc8e8517be33f92` |
| Initial driver | `c02776214dd6e633f44409c1f177acef639602fcd91cda27a020c836262aecb7` |
| Shared OCI template | `5aa722e2bb0f14bd602ddbea261354425152c52b8239bdc6beda480cf507c3dd` |
| Revised launcher | `7e2d3fa53144709fdc599cd879d46540c8215b35eb73a5abbd7430249718d7f9` |
| Revised fixture | `85e638cc05357fb889078f283e07a390bcdf6f713a349fe08a570e8555148035` |
| Revised driver | `bb2e75d01361bf05def7fefac39a81b16e25f1f5c088bf83b4e57496783f08bf` |
| Auditor | `121a1190ae4635c7becc20161cd8963634340b4caaeae1aeaf7857d93ea89a9f` |
| Overlap harness | `15558a915c7ac0882fc1d5c793c4a4700d8c2804e28d6af7bcc8ca658ab11ef2` |
| Direct-stop counts | `10f59461b9be00560e2897af23a192830052acecf492068927b3a609455321e6` |
| Full series | `9df1204892e48a7d257815bea418c20aee2eca160f77362e2f4acd4081745704` |
| Overlap series | `31db11f0278bbb4e02578ec4672c1aff4d695ca8c8965cda98726cccce245c2d` |

Incorrect fixture and policy digests each blocked admission before a new
intent was written. Final inspection found no trial processes, units,
workload cgroups or remaining Youki state directories. Private evidence
and bundles were retained for review.

## Limits

A lost launcher after transfer leaves the created init waiting on Youki's
[local start socket](https://github.com/youki-dev/youki/blob/v0.9.0/crates/libcontainer/src/notify_socket.rs).
The finite runtime deadline bounded the wait here. A general service needs
a separate solution for this interval. The stop observer depends on one
known executable and its signal behavior. A signal disposition cannot prove
health or application readiness for arbitrary workloads.

The driver checked actual cgroup membership, writable mount boundaries and
limits. It did not trace every attempted kernel write. Broader failure
injection, controller recovery, image management and cost comparison remain
outside this series. No ADR status changed.
