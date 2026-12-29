# Linux 0.2.0-dev.4 · Reviewed tags, layers and local image removal

See the [combined build](../compose/RESULTS.md), [inventory checks](RESULTS-dev4.md), [layered image trial](RESULTS-dev3.md), [previous stop and cache results](RESULTS-dev2.md)
and [ADR 0040](https://github.com/TrustCodeX/skifflet/pull/40).
The [published alpha](../../packaging/deb/NOTES.md) and disposable
Mac CLI remain separate.

## What runs where

- The [Rust CLI](../../crates/cli/src/main.rs) uses the
  [local client](../../crates/client/src/lib.rs). The
  [controller](../../crates/engine/src/main.rs) owns the image store and
  [lifecycle ledger](../../experiments/stage9/src/engine.rs). Only the three
  [reviewed Linux amd64 manifests](../../crates/engine/images.json) resolve.
  Use a local name, matching `NAME@sha256:HEX` or one of `hello-world:latest`,
  `alpine:3.23` and `bash:5.3`. Explicit tag pulls always consult Docker Hub,
  including on a cache hit. Require one matching platform in the OCI index
  and a reviewed child digest and size. A changed target fails the refresh.
  A local run uses the last verified binding and never pulls implicitly.
- The [store](../../crates/engine/src/store.rs) starts a bounded
  [Python worker](../../crates/engine/prepare.py) with UID/GID 65531,
  cleared groups and environment, and no new privileges. It uses anonymous
  HTTPS access to the official Docker Hub library. Only a blob redirect to
  the designated CDN is followed and the token stays with the registry.
  It verifies descriptor lengths and hashes, image defaults, platform,
  ordered diff IDs and normalized tree. Up to four gzip layers, at most
  5 MiB each, 10 MiB total compressed, 16 MiB expanded and 1,024 entries.
  Merge a virtual tree in order, applying ordinary and opaque whiteouts
  only to inherited entries. Materialize links last. Reject hard links,
  device nodes, path traversal and unsupported metadata.
- After the worker exits, the controller takes ownership and rechecks the
  manifest, config, layers and tree. It publishes the directory with a
  same-filesystem rename into `/var/lib/skifflet-v020d4/images/HEX`.
  Each entry holds content named by SHA-256, a read-only `rootfs` and an
  optional `index.json` for the bound tag. Only one worker runs at a time.
  Staging directories are invisible to inventory and run. Interrupted
  staging or retired data can remain on disk. There is no automatic collection.
  `skifflet rmi IMAGE` removes the whole local entry, including its one tag,
  by alias, matching digest or bound tag. It refuses an active pull or a
  referenced image until `rm` finishes cleanup. There is no force option.
  A lost removal reply requires inspecting inventory before further action.
  Cache hits are revalidated. Investigate corruption before further use.
- The [runtime profile](../../crates/engine/src/profile.rs) creates private
  bundles with hard links to immutable files, then verifies them before OCI
  creation. Only Alpine sleep receives a verified copy of the static
  [Rust init](../../crates/init/src/main.rs). Its hash participates in
  deployment and execution identity. The cached root remains unchanged.
  systemd signals PID 1, which forwards TERM to PID 2 and reaps it. The
  existing mixed stop policy still bounds an unresponsive workload.
  Inspect `main_process` and the child status in logs together. A stop receipt
  alone cannot prove graceful termination.
- The operator runs as root inside the VM. At most two workloads can run,
  one per image. Each has UID/GID 65532, a read-only root, no external
  network interface, no capabilities, no new privileges, half a CPU, 64 MiB
  and 32 tasks. The sleep profile adds fork, wait, signal and sleep calls
  with `kill` restricted to PID 2 and signal 15. There are no host shares,
  workload credentials, Docker daemon or persistent per-container shim.

## Reproduce in an isolated VM

Review [ADR 0001](../../docs/adr/0001-record-decisions-first.md) first.
Use a fresh disposable Debian 13 amd64 guest with systemd, cgroup v2,
persistent journald, no swap, at least 2 GiB free and no other workloads
or private data. Reserve unused UIDs and GIDs 65531 and 65532 exclusively
for this trial. The guest needs Python 3.11+, CA certificates, coreutils,
util-linux and libseccomp. Limit egress to the worker for HTTPS to
`auth.docker.io`, `registry-1.docker.io` and `production.cloudfront.docker.com`
with approved name resolution. The driver does not configure the firewall.

On a Linux amd64 builder with Rust, a C linker and libseccomp-dev, run
as a regular user. Build init separately for static linking.

```sh
cargo build --release --locked -p skifflet-engine -p skifflet-cli
rustup target add x86_64-unknown-linux-musl
CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER=rust-lld cargo build --locked --release -p skifflet-init --target x86_64-unknown-linux-musl
cargo test --release --locked --workspace
python3 -B -m unittest discover -s crates/engine
```

Transfer only the three selected executables, worker, pins and driver
through the approved management path. Verify checksums. In a trusted
directory on the guest with the same relative paths, run the following.

```sh
set -eu
dest=/opt/skifflet-v020d4
sudo test ! -e "$dest"
sudo test ! -e /var/lib/skifflet-v020d4
sudo install -d -m 0755 "$dest"
sudo install -m 0555 target/release/skifflet target/release/skifflet-engine "$dest/"
sudo install -m 0555 target/x86_64-unknown-linux-musl/release/skifflet-init "$dest/"
sudo install -m 0444 crates/engine/prepare.py crates/engine/images.json "$dest/"
start_preview() {
  sudo systemd-run --quiet --collect --unit=skifflet-v020d4.service \
    -p Type=exec -p RuntimeDirectory=skifflet-v020d4 -p RuntimeDirectoryMode=0700 \
    -p StateDirectory=skifflet-v020d4 -p StateDirectoryMode=0700 -p UMask=0077 \
    -p LimitCORE=0 -p MemoryMax=192M -p TasksMax=48 -p Restart=no \
    /opt/skifflet-v020d4/skifflet-engine controller
  for i in $(seq 1 50); do
    if sudo test -S /run/skifflet-v020d4/api.sock; then break; fi
    sleep 0.1
  done
  sudo "$dest/skifflet" info
}
start_preview
sudo python3 -IB validation/v020/trial.py --pull
sudo systemctl stop skifflet-v020d4
```

Remove temporary registry access and verify egress is blocked before
the second phase. The [driver](trial.py) requires an empty attempt ledger
and the three local images. It checks a failed tag refresh, temporarily
substitutes corrupt content in the disposable cache and restores it.
It removes the layered image after verifying its files and stops the controller.
Preserve incomplete trials privately and inspect unresolved attempts.

```sh
sudo python3 -IB validation/v020/trial.py
```

## Manual inspection

After a successful trial, start the controller again in the same shell.
The following pulls should hit the offline cache. Use new keys for new runs.

```sh
start_preview
s=/opt/skifflet-v020d4/skifflet
sudo "$s" pull hello-world
sudo "$s" pull alpine
sudo "$s" images
receipt=$(sudo "$s" run alpine --request demo-1 --json)
id=$(printf '%s' "$receipt" | python3 -c 'import json,sys; print(json.load(sys.stdin)["invocation"])')
sudo "$s" wait "$id"
sudo "$s" logs "$id"
sudo "$s" rm "$id" --request clean-demo-1
sudo "$s" inspect "$id"
```

Wait for `clean: true` in the JSON result and check `ps` before stopping
the controller with `sudo systemctl stop skifflet-v020d4`. Cleanup is asynchronous.
The fixed `run bash:5.3 --request KEY` hashes three files with BusyBox.
It never starts a shell or executes the image entrypoint. The other reviewed commands are `run hello-world --request KEY`, `run alpine --request KEY`
(read the release file), and Alpine with either `-- id -u` or `-- sleep 8`
after the key. The default Alpine shell is deliberately replaced.
Use `stop INVOCATION --request KEY` to request termination.

## Read-only inventory

Use `skifflet image inspect alpine:3.23` to revalidate one local image and
read the config digest, normalized tree hash, ordered layer digests,
compressed byte counts and uncompressed diff IDs. The `referenced` field
uses the same ledger predicate as removal. A pull in progress can also
block removal. Inspection never refreshes the tag or contacts a registry.

`skifflet ps` shows active or unresolved attempts. `skifflet ps -a` shows
up to 32 recent invocations, including cleaned records. These are native
attempts, not Docker container generations. Continue with
`skifflet ps -a --before INVOCATION` using the last returned ID.
The read-only `history` operation accepts `limit` from 1 to 32 and an
optional exclusive `before` cursor in the same ledger. The response
includes `next` when another page exists. Newer insertions leave that
boundary stable. Individual results and cleanup state can still advance.
The CLI negotiates `history` and `imageinspect` independently.

## Local protocol

Only root peers on `/run/skifflet-v020d4/api.sock` can exchange frames.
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

A cold `pull` returns `pending` and a pull ID. The CLI polls `pullstatus`
with the same image and ID for up to 100 seconds. The worker has a
90-second budget and two seconds of kill grace. Duplicate requests
share a pending job. An immediate verified hit returns `cached: true`.
Pull IDs are transient. If a restart loses one, inspect `images` and
retry the same pin. Committed content survives a controller restart.

An accepted run receipt identifies an invocation. Use `inspect`, `wait` and
`logs` with that exact identity. A lost mutation reply is ambiguous.
Repeat the same inputs and key under the original engine and image.
Changed inputs conflict within that scope. An application exit, signal
and transport error have distinct meanings. Logs are a bounded journal
tail with partial coverage. The serial controller, single protocol pair
and root-only peer policy still need broader qualification.
