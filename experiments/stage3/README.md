# Stage 3 · Recover an exit once after unit collection

Can the controller lose its response to a start request, disappear before
the application runs and recover the correct result after the systemd unit
has gone? This standalone [ADR 0007 experiment](../../docs/adr/0007-evaluation.md#advance-one-question-at-a-time)
uses two short OCI jobs that exit 0 and 42. See the [results](results/README.md)
for the measured scope.

## Ownership and ordering

1. The [driver](run.py) prepares an immutable local request and one bundle
   from the [stage 1 template](../stage1/config.template.json). Each job has
   an empty Interface and Dependency contract, a Service key under
   `example.test/lab/fixtures` and a fresh workload, invocation and reserved
   Instance. The invocation is also the retry key for this single local
   client. Retries use the same private directory.
2. systemd starts the privileged [controller](src/main.rs) in its own unit.
   The [shared SQLite store](../stage2/src/store.rs) commits the request
   before the [host adapter](../stage2/src/host.rs) asks for a workload
   service. The original [launcher](../stage1/src/main.rs) creates an OCI
   init as a sibling, publishes its identity and transfers it to PID 1.
3. The controller binds the Instance to the waiting init and commits a
   pending recovery record. It kills itself with SIGKILL before replying.
   The driver checks the controller's `ExecStopPost` record and unit
   collection. The launcher is still blocked on its last checkpoint.
4. The independent observer verifies both manager identities, the live
   pidfd, parent, start time, membership, mounts, descriptors and limits.
   It takes an exclusive SQLite lock and then permits OCI start. The job
   writes to stdout and stderr and exits. The workload's `ExecStopPost`
   writer publishes a private file without using the database. The observer
   holds the lock until the result exists and the service and cgroup have
   disappeared. It checks that the original init exited and reads both
   journal markers for that invocation.
5. Fresh, short-lived controller processes reopen the same request. The
   test driver invokes them locally and checks their actual wait status.
   A repeated `submit` returns the original invocation without requesting
   another unit. A changed intent fails validation. The expected code in
   the test plan is never supplied to the result importer as evidence.

## Interrupt every recovery

Each trial exercises all of these steps in order. The [ledger](src/ledger.rs)
commits the result and recovery state together. The receipt is generated on
insertion. The [auditor](audit.py) compares it at every later checkpoint.

| Injection or retry | Required observation |
| --- | --- |
| Temporarily move the genuine result aside after collection | Unknown outcome, zero results, runtime untouched. Restore the same file. |
| SIGKILL after flushing the transaction's dirty pages and before commit | A nonempty rollback journal. Reopen through the controller and verify rollback to unknown with no result. |
| SIGKILL immediately after commit | Exactly one receipt with the independently recorded code and original evidence. Cleanup remains pending. |
| SIGKILL after marking cleanup in progress, before deletion | Same receipt. The owned runtime directory still exists. |
| SIGKILL after non-forced deletion, before recording completion | Same receipt. The runtime is absent and cleanup is still in progress. |
| Recover twice and repeat the original request | Complete cleanup, return the same receipt and code twice, preserve one creation and one exit. |

The controller rechecks the boot, invocation, manager, binding, recorded
process, unit and cgroup before cleanup. The original library helper checks
the runtime ID, bundle, recorded PID, hooks and stopped state before calling
`delete(false)`. A missing runtime can complete an interrupted cleanup only
after the cleanup intent was committed. An unexpected PID or cgroup blocks
the operation. Keep private evidence after cleanup.

In the separate `conflict` mode the driver first completes the same sequence.
It then presents a different, internally consistent exit code for the same
identity. The genuine file remains private under a temporary name and is
restored immediately after the check. Recovery must preserve the original
receipt and exit, enter quarantine and remain blocked on the next retry.
No test edits a previous stage's trial records.

## Safety and reproduction

Use only an approved disposable [reference guest](../../docs/adr/0010-host-compatibility.md)
under [ADR 0006](../../docs/adr/0006-isolation.md). Check the snapshot and
network isolation independently. Use private SSH management, local files
and fixed inputs. No catalog, network service, image pull or application
credentials are needed. Keep `/opt` and `/var/lib` on the same filesystem.
The fault injector intentionally terminates controller processes.

Use a Linux x86-64 build host with Rust 1.100, a C compiler and Python 3.11
or newer. Follow the [stage 1 build instructions](../stage1/README.md#build-and-validate)
for the original launcher, payload, template and driver. Install the
[stage 2 controller](../stage2/README.md#build-and-check) for its controller
exit writer. All inputs must be root-owned and read-only in the guest.
The stage 3 build links the stage 2 library from the same checkout.
Run these commands from `experiments/stage3`.

```sh
cargo build --release --locked
cargo test --release --locked
cargo fmt --check
cargo clippy --locked --release --all-targets -- -D warnings
python3 -B -m unittest -v test_audit
sha256sum target/release/skifflet-stage3 run.py audit.py
```

Transfer those three files to a private staging directory in the guest.
Compare their SHA-256 digests with the build host before installation.

```sh
sha256sum skifflet-stage3 run.py audit.py
sudo install -d -m 0755 /opt/skifflet-stage3
sudo install -m 0555 skifflet-stage3 run.py audit.py /opt/skifflet-stage3/
cd /opt/skifflet-stage3
sudo python3 -I -B run.py smoke manifest
```

Review all eight input hashes, fault points and limits. The manifest digest
covers the sorted JSON map of installed paths and hashes. Verify this value
against the reviewed files and set `MANIFEST`. The workload uses the original
CPU, memory and task budgets with a 15 s startup timeout, 30 s runtime limit
and 5 s stop timeout. The submitting controller uses `KillMode=mixed` and a
40 s runtime limit. The driver bounds individual recovery commands at 10 s.

```sh
sudo python3 -I -B run.py smoke "${MANIFEST:?}"
sudo python3 -I -B run.py conflict "${MANIFEST:?}"
sudo python3 -I -B run.py series "${MANIFEST:?}"
sudo python3 -I -B audit.py "${SERIES_ID:?}" > series.csv
```

Audit each printed run ID separately. The main series alternates 100 jobs
of each exit code. Stop on failure and inspect the original evidence before
retrying. Keep `/var/lib/skifflet-stage3` and the per-attempt directories
under `/var/lib/skifflet-stage1` private. Only the reviewed CSV with
ordinals, exit codes, final states and elapsed microseconds is intended
for publication.
