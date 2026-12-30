# Linux 0.23.0-dev.1 · Observe a project with the Docker CLI

On 2026-12-30 the unmodified Linux amd64 Docker CLI 29.9.3 (5457199)
negotiated API 1.56 with the [optional adapter](../../crates/docker/src/main.rs).
The guest ran Debian 13.8, kernel 6.12.122+deb13-amd64, systemd and
cgroup v2 with four virtual CPUs and 8 GiB of memory. There was no
Docker daemon or default Docker socket. The operator selected a single
project. All mutations used the native CLI.

After lab setup, the dedicated reader can use these commands.

```sh
docker --context skifflet inspect inventory-cache-1
docker --context skifflet images --digests --no-trunc
docker --context skifflet logs --tail 1 inventory-cache-1
docker --context skifflet stats --no-stream
docker --context skifflet network ls
docker --context skifflet volume ls
```

## What the client saw

| Command | Evidence | Scope |
| --- | --- | --- |
| inspect | Both names, full container IDs and unique prefixes matched native identities. Checked health, UID, CPU, memory, PID limits, addresses and the cache mount. | Container inspection only. No arguments, environment values, host paths, tmpfs details or filesystem size. Ambiguous prefixes return 409. |
| images | One config digest for both containers, two references to the same image, no tag, 9.9 MB of compressed layers. | Only images referenced by current project members. Both size columns describe compressed layer bytes. Filesystem use, sharing and image age are unknown. |
| logs | Both services emitted the approved startup and TCP readiness messages. Tail one returned the latter. | Non-TTY stdout records from the current invocation. Up to 64 journal lines considered per service. No follow, timestamps, historical cursor, arbitrary output or stderr-only mode. |
| stats | CPU, memory, network traffic and tasks on both services, including continuous output and a one-shot listing. Memory and task counts cross-checked against the workload cgroups. | Two samples at least 250 ms apart. CPU deltas require the same invocation. Network totals exclude loopback. No measurements on stopped containers. |
| network ls | One internal local IPv4 bridge. Its ID matched both inspect results. | Logical project networks, including membership while stopped. No global or external networks. |
| volume ls | One local named volume. Its native identity survived restart, stop, resume, replacement and down. | Current project ownership checked by the controller. No host mountpoint. The test removed the volume by exact ID after down. |

The guest did not delegate the I/O controller to the workload. The API
omits block counters when `io.stat` is missing. Docker renders `0B / 0B`
in that case. This is not a measurement. Likewise the CLI can render the
Unix epoch for missing image creation time and year one for an undated
network. Docker CLI 29 ignored a digest-only RepoDigests list during the
pilot. The adapter sends the same pinned reference in RepoTags, preserving
the digest and the client's `<none>` tag.

## Boundaries

[ADR 0061](../../docs/adr/0061-observe-docker-project.md) extends the
[previous listing trial](../v0220/README.md). The adapter only receives
authenticated controller projections. The operator must opt in. The CLI
and adapter share one reader UID, so that UID can read both projections
directly. The adapter runs without capabilities in its own network
namespace. The native operator socket, ledger, journal directories and
service manager sockets are hidden. One controller log worker at a time
can emit four reviewed literal messages from the synthetic workload.
The client cannot supply a journal filter, path, PID or project name.

One request per connection, at most eight workers, 8 KiB request headers
and 64 KiB native frames. The additional GET routes are
`/containers/{id}/json`, `/containers/{id}/logs`, `/containers/{id}/stats`,
`/images/json`, `/networks` and `/volumes`. The restricted `/events`
subscription used by stats without names samples container transitions
only. It has no history or delivery guarantee. Live stats and event
connections have a 60-second sampling window. Failed snapshots, client
disconnects and stale samples end streams. The adapter can refuse a
transitional snapshot. Unsupported options, writes and other API
versions fail explicitly. There is no claim for the Compose plugin,
Docker mutations, production deployments or macOS.

## Reproduction inputs

| Artifact | SHA-256 or commit |
| --- | --- |
| Rust source | `8767141b95f328c5e3c4ae11c81b1c0e89bc5398` |
| Original Docker CLI | `be24a4c6ba82b1db4f53bc34adc778bbeae12ab3b5bdaeab7d15846c0e5976bc` |
| [Project](inventory.yaml) | `5a054bdec76d756c18a6921c8ee38c66ae5a8f4abd51472fc1c13ed4b565037e` |
| Cache-only change | `9d254c211bc01fed4e217f20e9693b95aca5b637990f147f328a4df584f6b769` |

The local Redis derivative ran offline as UID 65528 on read-only roots
with one CPU, 64 MiB and 32 tasks per service. Cache used inventory_data
at /data. Queue used a 1 MiB tmpfs. Both listened on their own loopback.
There were no public ports, shared folders, real credentials or downloads.

## Reproduce in a fresh disposable guest

Build the controller, native CLI and adapter from the recorded source.
Use the separate static musl build for the two in-container helpers.

```sh
cargo build --release --locked -p skifflet-engine -p skifflet-cli -p skifflet-docker
cargo build --release --locked -p skifflet-init --target x86_64-unknown-linux-musl
```

Install the five executables under /opt/skifflet-v0230 with root ownership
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
cd /opt/skifflet-v0230
install -d -o 0 -g 65526 -m0750 /run/skifflet-v0230-reader
install -d -o 65526 -g 65526 -m0700 /run/skifflet-v0230-client /run/skifflet-v0230-docker
systemd-run --unit=skifflet-v0230 --collect -p Type=exec \
  --setenv=SKIFFLET_OFFLINE=1 --setenv=SKIFFLET_INVENTORY_PROJECT=inventory \
  -p RuntimeDirectory=skifflet-v0230 -p RuntimeDirectoryMode=0700 \
  -p StateDirectory=skifflet-v0230 -p StateDirectoryMode=0700 -p UMask=0077 \
  -p LimitCORE=0 -p MemoryMax=2G -p TasksMax=48 -p Restart=no \
  -p IPAddressDeny=any -p 'IPAddressAllow=127.0.0.1/32 10.42.0.0/23' \
  /opt/skifflet-v0230/skifflet-engine controller
```

After the controller is ready, use the private config for every Docker
command. The trial owns the inventory project and restarts its adapter.

```sh
./skifflet pull fixture/redis@sha256:1d08193a2eb9285a88374e2e6abc8b4c9f4d29297ee5d02fb29e4ab4746ce8bf
reader() {
    setpriv --reuid=65526 --regid=65526 --clear-groups --no-new-privs \
      env -i HOME=/run/skifflet-v0230-client PATH=/usr/bin:/bin \
      DOCKER_CONFIG=/run/skifflet-v0230-client/config ./docker "$@"
}
reader context create skifflet --docker host=unix:///run/skifflet-v0230-docker/api.sock
sh adapter.sh
python3 -IBu trial.py
reader context rm skifflet
systemctl stop skifflet-v0230-docker skifflet-v0230
```

## Audit

Two consecutive full runs of [trial.py](trial.py) passed on fresh
generations. Each compared the original client with native state before
launch, while healthy, after an adapter restart and a cache restart,
while stopped, after resume, after a cache-only replacement and after
down. IDs and creation times survived restart and resume. The replaced
ID failed inspection and log lookup. The queue was unchanged. Cancelling
live stats released all workers. Wrong peers were disconnected on all
three sockets. Unsupported options and writes failed. In a separate
check with the controller stopped, the images command failed explicitly.

The first live cancellation check timed out at eight seconds. Four
isolated repetitions passed. The final harness allows 15 seconds for two
updates from both services. This changes only the test deadline. Another
pilot established that the CLI writes an empty array to stdout alongside
a nonzero exit and a diagnostic for failed container inspection. The
test checks all three. The teardown follows the active project revision.

The Rust suites executed 82 tests in the guest, including 12 adapter
tests. Formatting, Clippy and Ruff passed. The final audit covered
both ledgers including the initial pilot. All 32 attempts were resolved
and clean, all eight generations were down, SQLite integrity checks
passed and no project volumes remained. The operator removed only test
volumes by confirmed identity. No trial units or sockets remained.
The temporary context was removed, the default stayed unchanged and
the firewall ruleset hash matched the baseline. The guest stayed up.
