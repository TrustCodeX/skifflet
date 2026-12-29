# Linux 0.2.0-dev.1 · Reviewed OCI images

This development build runs two pinned Linux amd64 images through the
[shared controller](../../experiments/stage9/src/engine.rs). See the
[observations and forced stop](RESULTS.md) before running the trial. It
exercises parts of [ADR 0026](../../docs/adr/0026-image-management-and-oci-storage.md),
[ADR 0033](../../docs/adr/0033-product-architecture.md) and
[ADR 0034](../../docs/adr/0034-public-api-and-rust-client.md). The published
[alpha](../../packaging/deb/NOTES.md) and disposable Mac CLI remain separate.

## What runs where

- [prepare.py](../../crates/engine/prepare.py) runs once as an unprivileged
  user outside the controller. It requests the [pinned manifests](../../crates/engine/images.json)
  in the official Docker Hub library, checks descriptor sizes, hashes,
  platform, defaults and the uncompressed layer digest, then verifies both
  trees before publishing the directory. It supports one reviewed gzip
  layer per image, up to 5 MiB compressed and 16 MiB expanded. It rejects
  whiteouts, special files, unknown paths in the final tree and writes
  through symlinks. In-image absolute links become relative. Write bits
  are stripped and the installation normalizes ownership to root.
- [skifflet-engine](../../crates/engine/src/main.rs) is the only lifecycle
  writer. It admits two active workloads at most, one per image. Each run
  records the manifest revision, configuration hash, tree digest and
  invocation. The [profile](../../crates/engine/src/profile.rs) checks the
  source before admission, creates private directory trees with hard-linked
  immutable files and rechecks the result before OCI creation. It invokes
  the shared Youki launcher with the startup guard and cgroup checks.
  The image path cannot select the historical fault profiles.
- [skifflet](../../crates/client/src/main.rs) uses the [Rust client](../../crates/client/src/lib.rs).
  It has no SQLite, systemd or runtime dependency. Neither binary requires
  a Docker daemon. The controller makes no registry requests.
- The operator is root inside the disposable VM. Workloads run as UID and
  GID 65532 with a read-only root, private namespaces, no capabilities,
  no new privileges, half a CPU, 64 MiB and 32 tasks. Only the reviewed
  Alpine profiles add file access calls to the inherited syscall policy.
  The sleep profile also allows the two sleep calls. No host shares,
  workload networking, credentials or exposed control ports.

This is a bounded read-only image profile. It has no generic pull, build,
writable snapshots, garbage collection, arbitrary command, Compose, Docker
API or desktop support. The stage 10 catalog is outside this binary. Keep
the root store and evidence together. Cleanup removes runtime state and
retains bundles, receipts and results. Use a fresh guest for a new build.

## Reproduce on an approved disposable VM

Use the [Debian amd64 profile](../../docs/adr/0010-host-compatibility.md)
with systemd 257, cgroup v2, no swap, persistent journald and an unused
65532 identity. Reserve at least 1 GiB free. Keep `/opt` and `/var/lib`
on the same filesystem. Use a clean snapshot with no other workloads
or private data. Review the scope and limits under [ADR 0001](../../docs/adr/0001-record-decisions-first.md).

On a Linux amd64 builder with Rust, a C linker, libseccomp-dev and Python
3.11+, run from the repository root as a regular user.

```sh
cargo build --release --locked
cargo test --release --locked --workspace
python3 -B -m unittest discover -s crates/engine
python3 -B crates/engine/prepare.py target/images
```

For offline preparation, append `--offline DIRECTORY` containing the six
blobs named by bare SHA-256. Transfer the two release executables, the
prepared image directory and the review driver to the guest through the
approved management path. Preserve file modes and symbolic links. Verify
transfer checksums. Use only the reviewed artifacts. On the fresh guest,
with the same relative paths, run the following in a trusted directory.

```sh
set -eu
dest=/opt/skifflet-v020
sudo test ! -e "$dest"
sudo install -d -m 0700 "$dest"
sudo install -m 0555 target/release/skifflet target/release/skifflet-engine "$dest/"
sudo cp -a --no-preserve=ownership target/images "$dest/"
sudo python3 -IB validation/v020/trial.py
```

The [driver](trial.py) requires fresh state, starts a transient service,
restarts just the controller with a workload running and stops the controller
at the end. Inspect any unresolved result before further work. Preserve
failed runs privately. Never reuse the alpha ledger or delete a live unit.

## Manual inspection

On the same approved guest, after a successful trial, start the same
controller manually. Use new request keys for new attempts.

```sh
sudo systemd-run --quiet --collect --unit=skifflet-v020.service \
  -p Type=exec -p RuntimeDirectory=skifflet-v020 -p RuntimeDirectoryMode=0700 \
  -p StateDirectory=skifflet-v020 -p StateDirectoryMode=0700 -p UMask=0077 \
  -p LimitCORE=0 -p MemoryMax=192M -p TasksMax=48 -p Restart=no \
  /opt/skifflet-v020/skifflet-engine controller
s=/opt/skifflet-v020/skifflet
sudo "$s" info
sudo "$s" images
receipt=$(sudo "$s" run alpine --request demo-1 --json)
id=$(printf '%s' "$receipt" | python3 -c 'import json,sys; print(json.load(sys.stdin)["invocation"])')
sudo "$s" wait "$id"
sudo "$s" logs "$id"
sudo "$s" rm "$id" --request clean-demo-1
sudo "$s" inspect "$id"
```

Wait for `clean: true` in the JSON result and check `ps` before stopping
the controller with `sudo systemctl stop skifflet-v020`. Cleanup is asynchronous.
The reviewed commands are `run hello-world --request KEY`, `run alpine --request KEY`
(read the release file), and Alpine with either `-- id -u` or `-- sleep 8`
after the key. The default Alpine shell is deliberately replaced.
Use `stop INVOCATION --request KEY` to request termination.

## Local protocol

Only root peers on `/run/skifflet-v020/api.sock` can exchange frames.
Each connection carries a discovery exchange and one typed operation.
Prefix each UTF-8 JSON object with its length as a big-endian u32.
Requests are capped at 2 KiB and replies at 64 KiB. The server allows
450 ms for the two input frames. Version `[0,2]` is experimental.

```json
{"versions":[[0,2]]}
```

Check the returned engine ID, boot, scope, version, limits and advertised
operations. For example, send the following only if `run` is supported.

```json
{"version":[0,2],"operation":{"op":"run","image":"alpine","command":["id","-u"],"request":"uid-1"}}
```

An accepted receipt identifies an invocation. Use `inspect`, `wait` and
`logs` with that exact identity. A lost mutation reply is ambiguous.
Repeat the same inputs and key under the original engine and image.
Changed inputs conflict within that scope. An application exit, signal
and transport error have distinct meanings. Logs are a bounded journal
tail with partial coverage. The serial controller, single protocol pair
and root-only peer policy still need broader qualification.
