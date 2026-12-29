# Linux 0.4.0-dev.1 · isolated network trial

[ADR 0042](../../docs/adr/0042-isolated-network-preview.md) limits this
preview to one disposable Linux amd64 guest. Read the
[measurements and limitations](RESULTS.md) before running the trial.

## Command contract

On a running lab controller with the pinned Alpine image cached, choose
one web job. Omitting publication keeps HTTP inside the private network.

```sh
skifflet run alpine --request web-private --network lab -- web
```

For guest access, use this alternative after stopping the first web job.

```sh
skifflet run alpine --request web-local --network lab --publish 127.0.0.1:18080:8080 -- web
```

Use the invocation returned by the CLI to check `skifflet inspect WEB_ID`
and `skifflet logs WEB_ID`. Wait for the web listener marker. Then run
the peer. The curl command applies only to the published case, inside
the guest.

```sh
skifflet run alpine --request peer-1 --network lab -- client
skifflet wait CLIENT_ID
skifflet logs CLIENT_ID
curl --noproxy '*' http://127.0.0.1:18080/
```

Use the actual invocation IDs in place of WEB_ID and CLIENT_ID. Cleanup
is explicit. Wait for each invocation to report `clean` before discarding
its evidence.

```sh
skifflet rm CLIENT_ID --request remove-client
skifflet stop WEB_ID --request stop-web
skifflet wait WEB_ID
skifflet rm WEB_ID --request remove-web
```

Choose fresh request keys for a new run. Repeating a committed request
returns the historical receipt even after teardown. The API advertises
`labnetwork`. The Run command vector includes the network selector,
optional publication, separator and role. The engine accepts only the
three exact forms above. A binding in inspection does not certify HTTP
readiness. Ordinary runs keep their offline profile.

## Ownership and failure behavior

The [controller](../../crates/engine/src/network.rs) scopes receipts to
the two roles, keeps at most one current web generation and admits at
most two jobs in total. A published run reserves the real loopback
socket during admission. A failed transaction drops it. Only after
durable intent and verified systemd handoff can the helper take ownership
of that descriptor and attach the gated OCI process.

The [embedded Python helper](../../crates/engine/network.py) creates
a separate bridge namespace, checks process identity, pins namespace
descriptors and attaches veth pairs. It verifies interfaces and absence
of default routes. One process remains per live network. It drops groups,
switches to UID/GID 65530 and enables no new privileges before serving.
It answers fixed DNS A questions and optionally relays one bounded HTTP
GET at a time. It watches the web and controller with pidfds. A short
privileged process attaches each client. The guest's main network
namespace never hosts the bridge.

The [static Rust workloads](../../crates/init/src/bin/skifflet-net.rs)
run as PID 1 inside separate Alpine bundles. The client queries the
private DNS server directly, verifies a negative answer, then checks
that the response from web identifies the expected invocation. The DNS
fixture serves a single label with zero TTL. The relay accepts GET /
and sends a fixed request to the web endpoint. It cannot forward
arbitrary TCP traffic or caller-supplied destinations.

Loss of the controller withdraws the route. A new controller reconciles
the surviving job by stopping it. It will not reclaim the socket using
ledger data. The operator must request a new generation. Old cleanup
only releases the matching owner.

## Reproduce in a disposable VM

Use Debian 13 amd64 with systemd, unified cgroups, libseccomp, iproute2,
util-linux, nftables and Python 3.13. Require bridge and veth support,
no swap, idle UIDs 65530–65532, unused guest ports 8080 and 18080, no
other Skifflet units and a fresh v040 prefix. Retain guest egress
restrictions. Do not use production data. The test deliberately kills
its own controller. It never reboots the guest.

Build with Rust, the musl target and libseccomp development files.

```sh
cargo build --locked --release -p skifflet-engine -p skifflet-cli
CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER=rust-lld cargo build --locked --release -p skifflet-init --target x86_64-unknown-linux-musl
cargo test --locked --release --workspace
cargo test --locked --release --manifest-path experiments/stage9/Cargo.toml --features alpha
```

Install skifflet, skifflet-engine and the two static binaries skifflet-init
and skifflet-net as root-owned 0555 files in /opt/skifflet-v040. Install
[trial.py](trial.py), crates/engine/prepare.py and crates/engine/images.json
there as root-owned 0444 files. Under blobs/ stage only the reviewed Alpine
manifest, config and layer files named by bare SHA-256, also 0444. The
directories must be root-owned 0755. Leave /var/lib/skifflet-v040 absent.

Run `sudo python3 -IBu /opt/skifflet-v040/trial.py`. It starts the
transient controller with offline imports and a cgroup IP allowlist
limited to the fixture subnet and loopback. It leaves the controller
stopped, with evidence in the private state directory. Inspect any
failed run before starting a new trial in fresh state.
