# Stage 10 · Query the local engine and replay caller impact

The [stage 9 engine](../stage9/README.md) now has an opt-in Rust catalog
exporter and CLI. The reader is an isolated Python process. It joins
committed observations with fixed declarations. Only an explicitly
selected offline scenario supplies simulated routes and call evidence.

See the [audited results](results/README.md) and the proposed
[host report contract](../../docs/adr/0023-versioned-catalog-reports.md).

## Try the impact comparison without a guest

From this directory, run the same reader on synthetic inputs with Python
3.11 or newer. Neither command contacts the engine or any application.

```sh
python3 -IB reader.py impact drain B --scenario baseline
python3 -IB reader.py impact drain B --scenario gateway --caller A
python3 -B -m unittest discover -v
```

The baseline leaves a path to C for caller A. In the gateway scenario
A's path to C passes through B. Draining B removes both paths even though
C is still running. Try `--caller D` or `--caller E` to compare callers.
Append `--json` for the evidence, proposed change and immutable revision.

## Use the Linux CLI

The root operator can run these commands on the approved guest while a
pair of reviewed checkout replicas is live. Keep manual sessions separate
from the measured series. Use the private paths and unit from [trial.py](trial.py).

```sh
s=/opt/skifflet-stage10/skifflet
sudo "$s" services
sudo "$s" instances checkout --json
sudo "$s" dependencies consumer
sudo "$s" consumers checkout
sudo "$s" impact drain local
sudo "$s" catalog export
```

The inventory includes failed starts and terminal attempts. The job has
an explicitly empty contract. The setup failure has no declaration.
The declaration-only consumer can skip the optional checkout status check.
Local impact lists the live placements that would leave and the missing
facts for each declared dependency. No fixture listens on a port. A
running process cannot establish Interface readiness or consumer access.

The synthetic CLI path also works with the controller stopped. It uses
a different scope, requires the scenario flag and changes no runtime state.

```sh
sudo /opt/skifflet-stage10/skifflet impact drain B --scenario baseline
sudo /opt/skifflet-stage10/skifflet impact drain B --scenario gateway --caller A
```

## Observation boundary

1. The [Rust projection](export.rs) reads at most five committed attempts
   from the sole writer and rechecks live process identity. An unresolved
   phase, unsupported workload or oversized history fails the complete
   export. A reserved ID never becomes an Instance before OCI creation.
2. Each `skifflet.catalog.host/v1` frame names the trust domain, environment,
   namespace, host, controller generation, sequence, observation time and
   coverage. This one-boot profile uses Linux boot time in nanoseconds.
   A controller restart advances generation. The CLI requests a complete
   snapshot on demand. It exports no boot ID, PID, executable, cgroup,
   environment, request key, raw log or credential.
3. The [client](client.rs) closes its control socket before passing a
   snapshot to a dynamic user under systemd. The reader has a private
   network, no capabilities, no new privileges and a syscall filter denying
   sockets. The private evidence, runtime directory, system manager socket
   and D-Bus directory are inaccessible. The reader checks isolation at
   startup. Limits are 48 MiB, four tasks, 25% CPU, 128 KiB per output
   file and 120 seconds.
4. For repeated observations the driver runs `catalog read` on an inherited
   pipe. Each `catalog publish` makes one nonblocking atomic offer of at
   most 4,096 bytes including newline. Full or disconnected pipes lose the
   frame. The client reports the outcome and never retries. Its reader can
   resume from a fresh full snapshot. No controller transaction or manager
   action waits for delivery. A snapshot request itself still uses the
   controller's serial loop and bounded host checks.
5. The [reader](reader.py) checks strict local fields and the 30-second
   observation window. A single CLI query has its own receiver. One stream
   retains its history until exit. The [receiver](receiver.py) keeps at
   most 32 placements per host and 256 binding identities per scope in
   the offline model. Both directions of the Instance and invocation
   binding survive removal and generation changes. Conflicts invalidate
   coverage without renewing leases. An authorized full snapshot can
   restore a consistent view. A stale removal consumes its cursor alone.

The wire profile accepts only full, endpoint-free snapshots for the
fixed local scope. The typed offline model also exercises ordered
updates, removals, independent readiness and endpoint expiry, and
synthetic principals. The stage 6 adapter requires explicit conversion.
The [stage 7 fixtures](../stage7/scenarios.py) use exhaustive readiness
lists. The new reader records their source and represents an absent
observation separately from explicit unavailability. No live cross-host
transport, daemon discovery, remote authentication or drain action is
implemented.

## Reproduce the controlled series

Use the [stage 9 build prerequisites](../stage9/README.md#reproduce)
on an x86-64 Linux build host. Start in `experiments/stage10`. Use the
shared lockfile and keep the default launcher features.

```sh
(cd ../stage9 && cargo fmt --check && cargo clippy --release --locked --features catalog --all-targets -- -D warnings)
(cd ../stage9 && cargo test --locked --release --features catalog && cargo build --locked --release --features catalog)
mkdir -p target/files
cp ../stage9/target/release/skifflet target/files/
for item in 1:job 2:counter 4:limits; do
  rustc --edition=2021 -C linker=rust-lld -C opt-level=s -C panic=abort -C strip=symbols \
    --target x86_64-unknown-linux-musl "../stage${item%:*}/fixture.rs" -o "target/files/${item#*:}"
done
cp ../stage6/catalog.py ../stage7/reports.py ../stage7/impact.py ../stage7/replay.py \
  ../stage7/scenarios.py ../stage7/results/impact.csv reader.py receiver.py trial.py target/files/
(cd target/files && sha256sum skifflet counter job limits catalog.py reports.py impact.py replay.py \
  scenarios.py reader.py receiver.py trial.py impact.csv > manifest)
sha256sum target/files/manifest
```

Use a separately approved disposable Debian 13 amd64 guest with the
[stage 9 prerequisites](../stage9/README.md#guest-boundaries), no other
workloads, no shared folders or workload credentials, and no swap.
The four permitted workload names select fixed, offline payloads.
At most two can run concurrently, each under half a CPU, 64 MiB and
32 tasks. Use fresh stage 10 paths. Never move a live ledger. Keep the
stage 9 installation and evidence untouched.

Install the verified files in a root-owned `/opt/skifflet-stage10`
directory readable by the dynamic user. Require no writable ancestors
for other users. Compare the manifest digest with the trusted build
output before running any file. Transfer the reviewed audit separately.
The experiment kills only its controller and has a 260-second driver
alarm. Maintain independent supervision in case the driver disappears.

```sh
cd /opt/skifflet-stage10
sha256sum -c manifest
sudo python3 -IB trial.py
```

The driver creates private state and archives each stopped ledger under
`/var/lib/skifflet-stage10-trial`. From the reviewed source checkout use
the stage 7 reference digest to check the guest's results. Replace the
guest alias with the approved SSH target.

```sh
digest=$(sha256sum ../stage7/results/impact.csv | cut -d' ' -f1)
ssh guest "sudo -n python3 -IB - /var/lib/skifflet-stage10-trial $digest" < audit.py
```

Only the aggregate CSV is suitable for publication. Retain all private
inputs, per-attempt records, streams and databases inside the guest.
