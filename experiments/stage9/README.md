# Stage 9 · One local engine and CLI

Can a single Rust controller recover two OCI replicas after a crash, replace
one without disturbing its neighbor and retain a short job's exit after
unit collection? See the [guest results](results/README.md) and the
[public counts](results/series.csv). This is an instrumented Linux
experiment for [ADR 0020](../../docs/adr/0020-integrated-rust-engine.md)
and [ADR 0022](../../docs/adr/0022-local-api-and-cli.md).

## One executable, separate owners

- The [client and server](src/wire.rs) exchange one JSON request and reply
  over a private Unix socket per connection. The root operator is the only
  permitted peer. Directory permissions and Linux peer credentials both
  apply. Frames have a four-byte big-endian length. Requests allow 2 KiB
  and 150 ms, replies 64 KiB. There is no TCP endpoint.
- The [controller](src/engine.rs) owns a file lock and a single SQLite
  writer. It verifies the schema profile, executable, fixture, dependency
  lock and template digests on open. The guest profile uses a rollback
  journal, extra synchronization and foreign keys. An admission commits
  caller, workload, canonical arguments, key and invocation together.
  Only a new start creates an invocation. An exact retry returns the
  original receipt even after replacement.
- The [host adapter](src/host.rs) creates a private descriptor and approved
  bundle, requests a transient unit and arms the [stage 8 guard](../stage8/startup.rs)
  before handoff. The [launcher](../stage1/src/main.rs) embeds Youki
  `libcontainer` 0.9.0. It runs briefly, hands the waiting init to systemd
  and competes with cancellation for permission to release it. The
  three-second startup timer has no authority to stop a process that
  already passed its gate.
- The controller polls outstanding attempts and reconciles evidence by
  boot, invocation, manager ID and process identity. It never resubmits an
  ambiguous launch. Accepted work can progress without the client. A
  live match also requires the executable, cgroup, parent, start time and
  manager state. A reserved Instance becomes visible only on creation.
- systemd owns supervision, bounded stop and journal capture. Its post-stop
  helper publishes a result even when SQLite is locked. Reconciliation
  checks event identities and commits one canonical outcome. Cleanup
  requires a matching result, a collected unit and an absent cgroup.
  Runtime deletion retains the receipts, bundle and evidence. Conflicts
  enter quarantine. Missing results across boots block replacement.

The monitor is a serial polling loop. It can delay client replies during
host operations. A skipped or ambiguous observation does not establish
application readiness. The experiment does not subscribe to every systemd
event, discover arbitrary units outside the ledger or implement a catalog
exporter. See the [alpha criteria](../../docs/adr/0024-alpha-release-criteria.md).

## Local commands

On a separately approved guest with the controller running, use the
installed executable as the local operator. Keep manual trials separate
from the measured ledger. These commands exercise a short job.

```sh
s=/opt/skifflet-stage9/skifflet
receipt=$(sudo "$s" run job-error --revision v1 --request example-1 --json)
id=$(printf '%s' "$receipt" | python3 -c 'import json,sys; print(json.load(sys.stdin)["invocation"])')
sudo "$s" ps
sudo "$s" inspect "$id"
sudo "$s" wait "$id" --json
sudo "$s" logs "$id"
sudo "$s" rm "$id" --request cleanup-1
```

A successful wait for this job returns CLI status zero and a result code
of 42. A receipt only acknowledges intent. Use `inspect` to confirm
cleanup. To request shutdown of a running replica use
`sudo "$s" stop "$id" --request stop-1` with that replica's invocation.
Both `stop` and `rm` target an exact invocation. Append `--json` to any
command for the versioned envelope. Wait polls for up to six seconds.
Logs show a bounded tail of fixture markers from the matching manager
invocation. A partial or missing page is explicitly labeled.

The fixed map includes `checkout-a`, `checkout-b`, `checkout-c`, `job-zero`
and `job-error`. The remaining profiles in the driver intentionally inject
faults or exercise resource limits. No externally supplied OCI config,
arbitrary command, image, network, mount, Docker endpoint or Compose file
is supported. The [Mac session CLI](../macos/README.md) remains separate.

## Reproduce

Run unprivileged reader checks with Python 3.11 or newer from this directory.

```sh
python3 -B -m unittest -v test_audit
```

Use an x86-64 Linux build host with the [stage 1 prerequisites](../stage1/README.md#build-and-validate).
Build from this checkout so all shared Rust modules and templates are present.
Keep both default features enabled. Only this profile combines the stage 4
limit hooks and the stage 8 startup guard.

```sh
rustup target add x86_64-unknown-linux-musl
cargo fmt --check
cargo clippy --locked --release --all-targets -- -D warnings
cargo test --locked --release
cargo build --locked --release
mkdir -p target/files
cp target/release/skifflet trial.py audit.py target/files/
for item in 1:job 2:counter 4:limits; do
  rustc --edition=2021 -C linker=rust-lld -C opt-level=s -C panic=abort -C strip=symbols \
    --target x86_64-unknown-linux-musl "../stage${item%:*}/fixture.rs" -o "target/files/${item#*:}"
done
(cd target/files && sha256sum skifflet job counter limits trial.py audit.py > manifest)
sha256sum target/files/manifest
```

### Guest boundaries

Obtain separate maintainer approval for the experiment, faults and reboot.
Use a disposable Debian 13 amd64 guest with systemd 257, Linux 6.12, cgroup
v2 CPU, memory and PIDs controllers, persistent journald, no swap, no
other workloads, no guest shares or workload credentials and at least
1 GiB free. Require an unused UID and GID 65532, Python 3, libseccomp2,
coreutils, util-linux and the standard systemd tools. Keep inputs and
the ledger on one local filesystem for hard links. Use a fresh, root-owned
installation in `/opt/skifflet-stage9`. Verify its manifest hash through
a trusted channel and then check each file. Keep executables mode 0555
and the input directory and its ancestors unwritable by other users.

Limit concurrency to eight unresolved attempts. Each workload has half
a CPU, 64 MiB and 32 tasks. The parent service has one CPU, 256 MiB and
128 tasks with headroom for the delegated launcher. Only the PIDs fixture
allows the fixed fork test. No workload can access the controller socket.
The driver injects controller kills, one SQLite page quota, database locks
and evidence faults in this disposable tree. Never expose this test build
as a service for other users. The root-only marker files are test controls.

### Run the two phases

On the guest, run these commands from the verified installation. Require
an absent state directory before the first phase. A failed series needs
a fresh guest or isolated state tree. Preserve the failed evidence.

```sh
cd /opt/skifflet-stage9
sha256sum -c manifest
sudo mkdir -m 700 /var/lib/skifflet-stage9
sudo python3 -IB trial.py before
```

Wait for the explicit reboot checkpoint. The controller has exited. One
fixture remains active and a second result is withheld. Each driver phase
has a 180-second alarm. The alarm cannot cover driver loss or the gap
between phases. Maintain independent supervision. Check for unrelated work,
then perform a normal reboot of this guest alone. After reconnection run

```sh
cd /opt/skifflet-stage9
sha256sum -c manifest
sudo python3 -IB trial.py after
sudo python3 -IB audit.py /var/lib/skifflet-stage9 > "$HOME/stage9.csv"
```

The final phase stops the controller. Keep the guest evidence and ledger
private, including the deliberately quarantined runtime. The read-only
[audit](audit.py) emits fixed labels and counts. Repeating it on the same
evidence must give identical output. Numbered log counts can vary between
fresh runs. The original trial transferred the audit separately and ran
it on the stopped guest ledger.
