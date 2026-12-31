# Discover services without the deployment file

[ADR 0079](../../docs/adr/0079-native-compose-catalog.md) covers the
local Linux controller. Use a matching build of the CLI and engine. Older
controllers do not advertise the `catalog` capability.

```sh
skifflet catalog
skifflet catalog --json
skifflet catalog --project shop --json
```

## Contract

Send `{"op":"catalog","project":"shop"}` inside the negotiated operation
envelope on the private Unix API. Omit the project for all authorized
projects. The exact name must follow Compose admission rules. No file,
destination or registry lookup is involved. The controller requires the
current offline OCI Compose policy with private networking.

A successful `skifflet.catalog.compose/v1` snapshot contains at most two
projects and six services combined. Results sort by project and service.
An empty array can mean no match in the authorized set. Treat rejection,
an expired observation or an error as unavailable evidence. Never replace a
good inventory with an empty list on error. Stop using observations at
`expires_ms`, 15 seconds after `observed_ms` in Unix milliseconds.

| Field | Meaning |
| --- | --- |
| `project`, `project_id`, `generation` | Name, identity in the engine scope and deployment generation |
| `service`, `service_id`, `slot` | Project-local name, stable ID and the single supported slot |
| `service_revision`, `image_digest` | Effective configuration identity and pinned image |
| `phase`, `invocation`, `live_instance` | Attempt state, attempt ID and nullable current instance |
| `bindings` | Observed project-local IPv4 segments and loopback TCP publications owned by the invocation |
| `health`, `interface_ready` | Container health or unknown, and null for independent interface readiness |

A stopped member loses bindings and health evidence. A completed down
removes its project. A replacement can keep its service ID and host port
while changing invocation and binding IDs. Never use a port as identity.
A partial rollout can leave multiple effective revisions. The controller
checks member UIDs and requires coverage for a changed service from a
different revision. A publisher still needs explicit authorization and
a separate probe before routing traffic.

## Reproduce on Linux amd64

Use a disposable systemd VM, trusted sources and the repository's Linux
build prerequisites. Run Cargo as the build user. The following example
uses a fresh release target and the private network pilot feature.

```sh
set -eu
export CARGO_TARGET_DIR="$(mktemp -d)"
cargo build --locked --release -p skifflet-cli
cargo test --locked --release --no-run -p skifflet-client -p skifflet-engine \
  --features skifflet-engine/pilot-private-netns
dest=$(sudo mktemp -d /opt/catalog-check.XXXXXXXX)
sudo install -m 0555 "$CARGO_TARGET_DIR/release/skifflet" "$dest/skifflet"
for name in skifflet_client skifflet_engine; do
  output=$name
  if [ "$name" = skifflet_engine ]; then output=skifflet-engine; fi
  file=$(find "$CARGO_TARGET_DIR/release/deps" -type f -name "$name-*" -executable)
  sudo install -m 0555 "$file" "$dest/tests-$output"
done
sudo mkdir -p /opt/skifflet-v0380 /run/skifflet-v0380 /var/lib/skifflet-v0380
sudo bash validation/catalog-native/check.sh "$dest"
```

Review the harness before running it. Use only a protected staging path.
The harness sets up transient units with no network access beyond Unix
sockets and empty temporary mounts over the three preview paths. The
explicit API test checks these mounts before creating its own local
policy and socket. It uses an in-memory ledger and the engine exchange
handler. It never starts a workload or opens a persistent database.

For an optional comparison, supply a single compact line from an
authorized `skifflet compose -f FILE ps --json` on standard input to
`sudo CHECK_REFERENCE=1 bash validation/catalog-native/check.sh "$dest"`.
The reference check expects one healthy running service with one internal
address and one loopback publication. Keep the input private. These
expectations belong only to this fixture. The engine has no application
name or port allowlist specific to the example.

## Evidence from two independent Linux nodes

| Check | Node A | Node B |
| --- | --- | --- |
| Strict request schema | pass | pass |
| Catalog unit tests | 5 passed | 5 passed |
| Isolated API and real CLI, all / one project / unknown | 4 / 2 / 0 | 4 / 2 / 0 |
| Policy file removed | rejected | rejected |
| Ledger writes during reads | 0 | 0 |
| Existing Compose status projected by Rust | 1 healthy | 1 healthy |
| Matching internal / loopback bindings | 1 / 1 | 1 / 1 |
| Interface readiness | unknown | unknown |

The tests cover overlapping service names, unprobed workers, multiple
ports, port reuse, stopped and removed members, mixed revisions, scope,
redaction, malformed identity, size and expiry. The two explicit tests
are ignored by default and were run separately on each node. Formatting
and release Clippy passed with warnings denied for default and pilot
builds targeting Linux amd64.

The live comparison verified project and service identities, generation,
revision, image digest, invocation, instance, health and both bindings.
The installed controllers supplied read-only Compose status. Only the
shared projection ran on that live input. The new controller query and
CLI exchange ran against synthetic data. The deployed engines, workloads
and routing configuration stayed in place. Both replicas remained
eligible in the existing discovery pilot at the final check. This trial
does not validate an in-place upgrade or a new routing consumer.
