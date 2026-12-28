# Developer alpha 1 qualification

## Candidate

The [package build](build.sh) uses the stage 9 lockfile with the alpha
and catalog features.
Source revision `571d24ec1aaffb1d8595da3f9e0706add60222eb` contains the
executable, payloads, reader and packaging inputs. Subsequent changes to the external
review drivers do not enter the archive. The [procedure](QUALIFICATION.md)
describes the scope and the original test drivers.

- Debian 13.8 amd64 builder, GCC 14, dpkg 1.22.22, libc 2.41,
  libseccomp-dev 2.6.0-2 and Rust 1.101.0 (4fe83d837).
- Package `skifflet_0.1.0~alpha.1_amd64.deb`, 2,637,144 bytes.
- Package SHA-256 `063d054f7916ecd058bf649e996786993df1ead07e636037421757f20d560666`.
- Installed executable SHA-256 `2839ff256bcb5021ea89c6193abe145f78fb3ca18300645781e5d3c7af1a03bc`.
- A clean offline compilation and repeated packaging produced the
  same archive digest. The [archive check](verify_package.py) covers
  file ownership, CLI link, amd64 executables, scripts, source files,
  runtime manifest, version and inventory.

## Qualification matrix

Both guests use VirtualBox, 8 GiB of RAM, no swap, private state and
offline workloads. The concurrency column applies to the startup
driver. Ordinary CLI use allows two active workloads. The deadline
check must start no more than two seconds late.

| Guest | Linux | systemd | vCPUs | Concurrency | Rounds | Maximum check delay (µs) |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| Debian 13.8 | 6.12.122 | 257 | 4 | 8 | 100 | 214,515 |
| Ubuntu 26.04.1 LTS | 7.0.0-48 | 259 | 2 | 6 | 100 | 1,917,530 |

## Checks per guest

The [Debian](startup-deb.csv) and [Ubuntu](startup-ubu.csv) tables cover
1,600 attempts each. The [gate audit](gates.py) found 1,100 saves paired
with executor entry, 500 withheld starts and 100 correct results each
for exit 0 and exit 42. A saved state permits the executor to compete
with expiry. It does not imply passage or successful exec. Expiry won all
100 contended races on each guest. Separate cases demonstrated passage.
The waiting column records the last gate value. It includes the 100
failed timer setups and, on Ubuntu, one cancellation already collected
when its checker ran. All 1,600 runtime directories were empty after
collection on each guest.

The largest Ubuntu delay occurred on a replacement. Its gate had already
passed, the workload exited normally and the checker left it alone.
Only 82,470 µs of margin remained. Avoid relying on prompt scheduling
under contention.

Each engine audit covered 24 attempts, 21 confirmed instances and
23 cleanups. It included controller loss, identity recovery, replacement,
resource limits, storage faults and a guest reboot. One deliberately
conflicting result remained quarantined in each private test ledger.
The four reader modes reproduced the [stage 10 matrix](../../experiments/stage10/results/trace.csv)
and 92 synthetic caller assessments. Draining B reduced redundancy for A,
blocked D and left E unknown.

Both APT installations from the local archive left the service inactive.
The active controller caused the pre-removal script to refuse both
upgrade and removal when invoked directly. A normal removal after cleanup
preserved the database digest. Reinstallation recovered the original
exit 42. No active workload, controller, startup helper, timer or control
socket remained at the end.

### Route observation

The first Ubuntu snapshot comparison failed during a catalog query.
A control with no query also differed. Two IPv6 router advertisements
had decreasing time-to-live fields. We retained the original evidence,
[changed the observer](measure.py) to check the monotonic expiration time
with one second of rounding plus 100 ms for reads, and subscribed to
IPv4 and IPv6 route events before taking either snapshot. Any event
fails the check. Four extra Ubuntu observations spanning a countdown
tick passed. Both guests repeated the package test with clean ledgers
and the revised observer. There were no route events or changes in
the route entries, unit inventory or inspected invocations.

## Earlier Ubuntu findings

During a previous two-vCPU run a short job exited 42 while Youki was
writing its runtime state. The manager stopped the launcher, leaving
an empty state file. No tasks survived, but cleanup could not complete.
We preserved that ledger and rejected the build. The
[revised startup protocol](../../docs/adr/0021-startup-cancellation-and-deadline.md)
requires an acknowledgement after the launcher returns from start and
syncs the state file. Expiry still prevents late execution. This protects
the immediate-exit path. It cannot repair a damaged state file or guarantee
recovery from a storage failure.

Another earlier two-vCPU Ubuntu trial stopped after 40 complete rounds.
A racing executor refused entry and exited 125 with neither application
marker. The timer helper began its check 4,217,245 microseconds after the
deadline. The manager logged the start of this helper after the deadline.
This timing issue remains unexplained. We preserved failed batches and
kept them separate from the candidate.

## Memory and processes

Each row is a separate nine-sample window. Columns show persistent
processes, peak additional processes seen, median resident PSS and median
whole-guest memory in use (MemTotal minus MemAvailable). Memory is in KiB.

| Guest and load | Residents | Extra | PSS | Guest used |
| --- | ---: | ---: | ---: | ---: |
| Debian, stopped | 0 | 0 | 0 | 367352 |
| Debian, controller only | 1 | 0 | 4593 | 366116 |
| Debian, two replicas | 3 | 2 | 5206 | 380440 |
| Ubuntu, stopped | 0 | 0 | 0 | 465464 |
| Ubuntu, controller only | 1 | 0 | 4560 | 467288 |
| Ubuntu, two replicas | 3 | 1 | 5200 | 474804 |

The loaded controller calls systemctl through timeout during reconciliation.
The helper processes are short-lived. Resident PSS excludes them. Guest
memory includes the OS, caches and observer. The idle and stopped values
show background variability. These samples provide no Docker comparison.

## Earlier attempts and limitations

The first development build embedded a local Cargo path in diagnostics.
Moving the dependency cache to a neutral path changed the executable.
We set aside the earlier packages, preserved their private ledgers and
repeated the qualification on the candidate.

- On Debian with four vCPUs one CPU stress fixture exceeded its 1.2 s
  stop timeout despite a recorded signal handler. The manager reported
  SIGKILL. A repeat with an empty ledger passed. The cause is unresolved.
- On Ubuntu with four vCPUs two startup series stopped after 86 and 38
  full rounds. In the first, systemd terminated a checker and retried it.
  Its recorded check was 2.450 s late. The executor refused entry with
  status 125 and no application output. In the second, seven checks were
  between 2.227 and 2.379 s late in one round. Both series failed the
  two-second limit. Hypervisor logs contain clock lag messages. Causality
  is unresolved. With one vCPU and eight simultaneous cases the observer
  missed the intended early stop window. The process exited 0 but the
  test could not establish a wait. We retained the same timing and
  outcome checks for the separate two-vCPU profile.
- After reboot the first review driver lost its transient qualification
  setting and the CLI rejected the additional fault workload. The harness
  now restores that setting for the recovery phase, then removes it.
  An early process counter also treated temporary systemd queries as
  resident helpers. The observer now tracks original process identities
  and reports peak extra processes separately.

These observations constrain the recommendation to dedicated disposable
guests. No hard real-time, performance, production, physical host,
arbitrary image or Docker Compose support is claimed.

## Public beta verification

After maintainer approval, the [public beta](https://store.trustcode.me/apps/skifflet?channel=beta)
listed one amd64 package with the reviewed SHA-256. The stable APT index
contained no Skifflet entry. The public API returned a ready Linux x86_64
artifact. The downloaded package matched the reviewed file byte for byte.

We removed the local installation from each test guest. APT selected
`0.1.0~alpha.1` with the [scoped beta preferences](BETA.md). Ubuntu used
the live HTTPS repository. DNS resolution failed in the Debian test VM,
so we copied the public InRelease, indexes and package to a local file
repository on that guest. APT verified the signed metadata there. Direct
HTTPS installation on Debian remains unverified. Both installations
stayed inactive until requested, passed package and preflight checks,
matched the executable digest and recovered the original exit 42.

## Paçoca Live follow-up

The [TrustCode OS 0.1 Paçoca Live test](PACOCA.md) verified online
installation from the signed public beta on two amd64 boots. It covers
clock synchronization, loss of local state and the limits of the Live
profile.
