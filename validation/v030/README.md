# Linux storage preview

This branch follows [the storage design](https://github.com/TrustCodeX/skifflet/pull/47).
Use a fresh disposable Linux amd64 VM with the same systemd, cgroup v2 and
runtime prerequisites as the v0.2 experiments. No swap or concurrent
Skifflet deployment. Do not upgrade an existing ledger. Older validation
scripts target their own commits and deployment prefixes.

Build the locked workspace in release mode and build skifflet-init for
x86_64-unknown-linux-musl. Place the three executables (0555), engine
images.json and prepare.py, and this directory's Python scripts (0444) in
a root-owned /opt/skifflet-v030 (0755). Stage the reviewed Alpine manifest,
config and layer under blobs/ by SHA-256 without the algorithm prefix.
Use only verified offline inputs. Leave /var/lib/skifflet-v030 absent.

Run `sudo python3 -IB /opt/skifflet-v030/volumes.py`. This script starts
and stops its own transient controller, deliberately replaces disposable
directories, and requires a new state directory. Never use production data.
The CLI supports `volume create NAME`, `volume ls`, `volume inspect NAME`
and `volume rm NAME --id ID`. At most 16 local objects can exist.
Names are lowercase ASCII labels of up to 63 bytes starting with a letter
or digit. The only additional characters are underscores and hyphens.

## Registry validation

The registry-only build passed all 38 workspace tests on Linux amd64. Repeated creation returned
the same ID across a controller restart. Substituting a symlink or another
directory prevented access. Recreating a removed name gave it a new ID.
Removal with the previous ID failed and left the unrelated object intact.
SQLite integrity passed with no remaining objects, directories or units.
An interrupted filesystem/database update requires operator reconciliation.
The controller refuses unknown directories and never adopts them.

## Running the storage trial

Use the dev.2 binaries for **both** scripts on fresh state. The ledger
binds deployment identity to the binaries. Keep the guest offline, reserve
UIDs 65531 and 65532 and use Python 3, util-linux, libseccomp, Rust and
a C linker on a Linux amd64 builder. With the musl target installed, build
from the repository root.

```sh
cargo build --release --locked -p skifflet-engine -p skifflet-cli
CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER=rust-lld cargo build --locked --release -p skifflet-init --target x86_64-unknown-linux-musl
cargo test --release --locked --workspace
```

In the disposable VM, provision the operator fixture as root. Use a
new directory exclusively for the test. The harness temporarily replaces
this directory to check how the controller handles identity changes.

```sh
set -eu
mkdir -m 0755 /srv/skifflet-v030
mkdir -m 0555 /srv/skifflet-v030/input
printf 'skifflet-bind-v1\n' > /srv/skifflet-v030/input/marker
chmod 0444 /srv/skifflet-v030/input/marker
python3 -IB /opt/skifflet-v030/volumes.py
python3 -IB /opt/skifflet-v030/storage.py
```

Both scripts leave the controller stopped. The second requires the first
script's empty registry and zero prior attempts. It uses the pinned Alpine
manifest via the offline worker. See the [trial results](RESULTS.md).

## Command contract

When the lab controller is running and Alpine is cached, use
`skifflet run alpine --request KEY SELECTOR -- COMMAND`. Use a unique key
for each new job. An identical retry returns the original invocation.
The private Run API uses the selector, separator and fixed command as
the command vector for storage jobs. The `storagejobs` capability indicates
support. The engine resolves all paths and constructs the OCI spec.

| Selector | Read command | Copy command |
| --- | --- | --- |
| `--volume sample:/data` | `cat /data/release` | `cp /etc/alpine-release /data/release` |
| `--volume sample:/data:ro` | `cat /data/release` | `cp /etc/alpine-release /data/probe` (expected failure) |
| `--writable-root` | `cat /work/release` (fresh root) | `cp /etc/alpine-release /work/release` |
| `--bind input:/input:ro` | `cat /input/marker` | `cp /etc/alpine-release /input/probe` (expected failure) |

Every selector also accepts `sleep 8` for live inspection. Create the named
volume first with `skifflet volume create sample`. Use `wait`, `logs` and
`inspect` with the returned invocation ID. Request cleanup with
`skifflet rm INVOCATION --request KEY` and wait for `clean` before removing
the volume. The volume can retain only the reviewed release file. Removal
refuses unfamiliar contents. A cleanup request never removes the operator's
bind. The first valid bind admission pins the directory and file identities.

Ordinary profiles keep a read-only root. A writable root copies the full
tree and gives the job ownership only of /work in the image tree. Cleanup
discards that copy after the unit and runtime state are gone. The trial
uses a trusted, dedicated guest with stable operator-controlled directories.
Concurrent privileged changes to mount sources are outside this model.
No anonymous volumes, arbitrary paths, writable host binds, shared writers,
Compose execution or migration of existing state are included.
