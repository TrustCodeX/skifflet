# Linux 0.5.0-dev.1 · Compose counter

Run a small HTTP counter with [this Compose file](compose.yaml). The
[web and database services](../../crates/init/src/bin/counter/mod.rs)
are separate Rust processes in read-only Alpine OCI bundles. The engine
adds the static application binary to each bundle. Stock Alpine alone
does not contain it. See [ADR 0043](https://github.com/TrustCodeX/skifflet/pull/57)
and the [guest results](RESULTS.md).

## Try the application

In a disposable guest with the preview controller running in offline
mode, use a root shell with the preview CLI on PATH. Work in the directory
containing the reviewed compose.yaml. Keep all requests inside the guest.

```sh
skifflet pull alpine
skifflet compose -f compose.yaml plan --local
skifflet compose up -d
skifflet compose ps
curl --noproxy '*' -fsS http://127.0.0.1:18080/
curl --noproxy '*' -fsS -X POST http://127.0.0.1:18080/increment
skifflet compose logs web
skifflet compose logs db
skifflet compose up
skifflet compose ps --json
skifflet compose down
skifflet volume inspect counter_data
skifflet compose up
curl --noproxy '*' -fsS http://127.0.0.1:18080/
skifflet compose down
```

With fresh storage the first read returns `{"count":0}`. The increment
returns `{"count":1}`. The last read should still return 1. Only db
mounts the volume. The web service resolves db through private DNS
and speaks a fixed protocol over TCP. The host relay accepts only
GET / and POST /increment on guest IPv4 loopback.

## Operation and recovery

- The CLI compares the [normalized project](normalized.json) with the
  reviewed model. The engine checks it again on the private Unix API.
  The plan can check the local image inventory. Actual port and resource
  ownership checks happen at admission.
- Both forms of up return after startup and leave the services running.
  The controller waits for db before starting web. Web reads the count
  before reporting readiness. The project has a 12-second readiness
  deadline independent of the service lifetime.
- Use `--request KEY` on up or down to retry that operation. A key
  replays its original receipt even after the project changes. Use a
  fresh key for a new operation. Omit the flag to generate one.
  HTTP increments are separate writes and have no retry keys.
- Use ps for the current pair and logs for bounded journal snapshots.
  Append `--json` for structured results. Down stops web before db,
  clears the project view and retains the named volume. Removing the
  volume is a separate operation requiring its exact identity.
- Controller loss withdraws publication. After controller restart,
  inspect the failed project, run down and request a new up. An
  ambiguous project cannot start another writer.

## Reproduce the automated trial

Use a fresh Debian 13 amd64 VM with systemd, cgroup v2, libseccomp,
iproute2, util-linux, nftables, Python 3.13, bridge and veth support.
Keep guest egress restricted, swap disabled, UIDs 65530 through 65532
idle, ports 7070 and 18080 free and all other Skifflet units stopped.
Use only synthetic data. The trial intentionally kills its controller.

Build from the repository root with Rust, the musl target and libseccomp
development files installed.

```sh
cargo build --locked --release -p skifflet-engine -p skifflet-cli
CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER=rust-lld cargo build --locked --release -p skifflet-init --target x86_64-unknown-linux-musl
cargo test --locked --release --workspace
cargo test --locked --release --manifest-path experiments/stage9/Cargo.toml --features alpha
```

Stage the following root-owned files under `/opt/skifflet-v050` with
directories mode 0755. Leave `/var/lib/skifflet-v050` absent.

| Mode | Files |
| --- | --- |
| 0555 | skifflet, skifflet-engine, static skifflet-init and static skifflet-net |
| 0444 | [compose.yaml](compose.yaml), [trial.py](trial.py), [prepare.py](../../crates/engine/prepare.py) and [images.json](../../crates/engine/images.json) |
| 0444 | Under blobs/, the pinned Alpine manifest, config and layer, each named by its bare SHA-256 |

Run `sudo python3 -IBu /opt/skifflet-v050/trial.py` instead of the
manual session. The script starts its own transient controller, removes
its test volumes by ID after verifying persistence and stops the
controller. It preserves private ledger evidence. Inspect any failure
before using a fresh deployment for another trial.
