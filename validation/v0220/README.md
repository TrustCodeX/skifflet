# Linux 0.22.0-dev.1 · Read one Skifflet project with the original Docker CLI

**Verified for the commands below on Linux amd64.** On 2026-12-30 the
unmodified Docker CLI negotiated API 1.56 with the optional
[Skifflet adapter](../../crates/docker/src/main.rs). It listed the
two Redis services launched by the native CLI. There was no Docker daemon
or Docker socket on this guest. Use an explicit context as the designated
reader after performing the lab setup below.

```sh
docker --context skifflet ps
docker --context skifflet ps -a --no-trunc --format json
docker --context skifflet ps -q --filter name=cache
docker --context skifflet ps --filter label=com.docker.compose.project=inventory
```

The unqualified command uses the caller's selected endpoint. The isolated
test config kept its default pointing to the usual Docker socket, where
a plain `docker ps` failed. The adapter implements a read-only subset.
The original Compose plugin, Docker mutations, packaging and macOS remain
outside this result. See [ADR 0060](../../docs/adr/0060-read-only-docker-inventory.md).

## Evidence and limits

| Input | Observed |
| --- | --- |
| Guest | Debian 13.8, kernel 6.12.122+deb13-amd64, 4 vCPUs, 8 GiB, systemd and cgroup v2 |
| Tested Rust tree | `23168754590831f391af8195479cbd01ac213942` |
| Client | Docker CLI 29.9.3, build 5457199, linux/amd64 |
| Official CLI package SHA-256 | `d75fe7383c11d1399736f937b2146019f0b38801c96358664dd3c85ca97188f0` |
| Extracted executable SHA-256 | `be24a4c6ba82b1db4f53bc34adc778bbeae12ab3b5bdaeab7d15846c0e5976bc` |
| Project SHA-256 | `e9a048525a282fa7f4fbc338789dbf846060abda2289981c4aca99da9fe0d892` |
| Replacement SHA-256 | `684a83ab85f7df37ad99adb3fce103f9b4d6f7db441609f31d188790c3040ca2` |

Two complete [trial runs](trial.py) passed on the same controller with
separate project generations. The only workload input was the verified
[local Redis derivative](inventory.yaml). Each process ran as UID 65528
on a read-only root with one CPU, 64 MiB, 32 tasks and a 1 MiB scratch
tmpfs. Both listened on their own loopback with no guest port or egress.
The native CLI performed every lifecycle operation.

| Observation | Result |
| --- | --- |
| Before up and after down | Empty list even with all requested |
| Running | Two healthy rows, matching digests, executable names and stable IDs |
| Filters | Name substring, ID prefix, running or exited state and project/service labels |
| Native restart cache | Same IDs and creation times, new cache invocation only |
| Stop then resume | Ordinary list empty while stopped, both exited rows visible with `-a`, both IDs preserved on resume |
| Change only cache maxclients | Queue untouched, new cache ID, old full ID absent |
| Adapter restart | Same two active services, IDs and invocations |
| Authorization and refusals | Wrong UID disconnected on both sockets, reader denied native socket and ledger, writes refused, inventory unchanged |
| Additional detach check | Without the adapter the original client failed and both native services continued running |
| Additional controller stop check | A missing controller produced an inventory error instead of an empty list |

The controller records Unix creation seconds in the generation recipe.
The full wire ID is the lowercase SHA-256 of the UTF-8 prefix
`skifflet:container:` followed by the native container ID. It never uses
the process invocation as the container ID. A current stopped generation
remains visible until removed. Historical attempts stay in the native
ledger. Names use `project-service-1`. The two Compose labels are
derived from project membership. Only the executable is shown in COMMAND.
Health is reported when confirmed. Unsupported transitional states and
published ports fail the entire projection.

### Wire contract

| Method and path | Behavior |
| --- | --- |
| HEAD or GET /_ping | 200 with API-Version 1.56 and Linux OS, GET returns OK |
| GET /version | 200 with Skifflet version and identical minimum and maximum API versions |
| GET /v1.56/containers/json | 200 with an array of summaries, 503 on unavailable inventory |
| Older or newer API, malformed option | 400 with message |
| Unimplemented route or mutation | 404 or 405 with message |

The list and version also accept unversioned paths. Each HTTP/1.1
connection accepts a single bodyless request with at most 8192 header
bytes. The adapter closes on timeout, rejects credential headers and
does not log raw messages. The guest client issued HEAD /_ping followed
by the versioned list request. The inventory uses a capped, one-way
native frame with no operation selector. The controller checks live
members and makes no blocking read from the adapter.

Use bounded literal name filters. Regular expressions, size accounting,
volume filters, general inspect, info, events, logs and write routes are
unsupported. This CLI's `--format '{{json .}}'` asks for size=1 and is
rejected like `--size`. Use `--format json` instead. The CLI can render
defaults such as 0B or empty network and mount columns for omitted
fields. They provide no evidence about disk usage, mounts or networking.

### Trust boundary

The controller defaults to no inventory listener. The operator selects
one project for UID 65526. This must be an unused, dedicated local UID,
never assigned to workloads. The CLI and HTTP service share that
principal. Both receivers enforce SO_PEERCRED, and the adapter checks
that the projection comes from root. This principal can read the same
projection directly. There is no delegated multi-user authorization.

The HTTP process ran with zero effective capabilities and no new
privileges in a private network namespace. Its [transient service](adapter.sh)
hides the native socket, state, client config and service manager sockets.
A numeric systemd user without a passwd record failed in the pilot.
The lab uses setpriv to drop all capabilities and switch IDs before exec.
A stale HTTP socket initially blocked restart. The adapter now locks its
private directory and retires only its own refused socket. Tests cover a
live listener, lock contention and an unrelated file.

## Reproduce in a fresh disposable guest

Build the controller, native CLI and adapter from the recorded source.
Use the separate static musl build for the two in-container helpers.

```sh
cargo build --release --locked -p skifflet-engine -p skifflet-cli -p skifflet-docker
cargo build --release --locked -p skifflet-init --target x86_64-unknown-linux-musl
```

Install the five executables under /opt/skifflet-v0220 with root ownership
and mode 0555. Stage the checked Docker CLI there as docker. Extract
only the client from the verified trixie package. Place prepare.py and
images.json from crates/engine, inventory.yaml, policy.py, trial.py
and adapter.sh alongside the executables. Use root-owned 0444 inputs.
Stage only the Redis manifest, configuration and layer blobs from the
[v0.21 fixture](../v0210/FIXTURE.md) under blobs, named by SHA-256 hex.
No registry requests or credentials are necessary.

Generate next.yaml with the first service's maxclients changed from 32 to
31. From the unprivileged staging directory run
`sed '1,10s/"--maxclients", "32"/"--maxclients", "31"/' inventory.yaml > next.yaml`.
Verify both file digests and install both files with mode 0444. As an unprivileged builder, from the
installation directory, run `python3 -IB policy.py`. Review its proposed
two grants before installing the output as root-owned mode 0444 hub.json.
Never generate grants from untrusted YAML. With the lab otherwise idle,
as the operator on that guest only, use the following setup.

```sh
cd /opt/skifflet-v0220
install -d -o 0 -g 65526 -m0750 /run/skifflet-v0220-reader
install -d -o 65526 -g 65526 -m0700 /run/skifflet-v0220-client /run/skifflet-v0220-docker
systemd-run --unit=skifflet-v0220 --collect -p Type=exec \
  --setenv=SKIFFLET_OFFLINE=1 --setenv=SKIFFLET_INVENTORY_PROJECT=inventory \
  -p RuntimeDirectory=skifflet-v0220 -p RuntimeDirectoryMode=0700 \
  -p StateDirectory=skifflet-v0220 -p StateDirectoryMode=0700 -p UMask=0077 \
  -p LimitCORE=0 -p MemoryMax=2G -p TasksMax=48 -p Restart=no \
  -p IPAddressDeny=any -p 'IPAddressAllow=127.0.0.1/32 10.42.0.0/23' \
  /opt/skifflet-v0220/skifflet-engine controller
```

After the controller is ready, use the private config for every Docker
command. The trial owns the inventory project and restarts its adapter.

```sh
./skifflet pull fixture/redis@sha256:1d08193a2eb9285a88374e2e6abc8b4c9f4d29297ee5d02fb29e4ab4746ce8bf
reader() {
    setpriv --reuid=65526 --regid=65526 --clear-groups --no-new-privs \
      env -i HOME=/run/skifflet-v0220-client PATH=/usr/bin:/bin \
      DOCKER_CONFIG=/run/skifflet-v0220-client/config ./docker "$@"
}
reader context create skifflet --docker host=unix:///run/skifflet-v0220-docker/api.sock
sh adapter.sh
python3 -IBu trial.py
reader context rm skifflet
systemctl stop skifflet-v0220-docker skifflet-v0220
```

Audit the ledger, service state and listener inventory before retiring
only the two trial sockets and temporary context directories. Our final
audit found four down generations including pilot and detach checks,
16 clean attempts, an intact SQLite ledger, no active trial units,
no Docker socket and the original firewall hash. The guest stayed up.
The Rust suites passed 80 tests including seven adapter checks.
