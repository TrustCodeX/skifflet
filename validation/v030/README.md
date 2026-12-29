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

On Linux amd64 all 38 workspace tests passed. Repeated creation returned
the same ID across a controller restart. Substituting a symlink or another
directory prevented access. Recreating a removed name gave it a new ID.
Removal with the previous ID failed and left the unrelated object intact.
SQLite integrity passed with no remaining objects, directories or units.
An interrupted filesystem/database update requires operator reconciliation.
The controller refuses unknown directories and never adopts them.
