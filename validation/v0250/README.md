# Linux 0.25.0-dev.1 · Standalone jobs with the Docker CLI

On 2026-12-30 the unmodified Docker CLI 29.9.3 (5457199) negotiated API
1.56 on a Debian 13.8 amd64 guest running kernel 6.12.122+deb13-amd64.
The controller imported the official BusyBox 1.37.0-musl platform
manifest directly from Docker Hub. No Docker daemon or default Docker
socket was present. The native controller owns image publication,
container identity, admission, execution and exit records.

## Verified behavior

| Command | Observation |
| --- | --- |
| docker pull | Started with an empty local store. Matched the platform digest in the CLI response and native inventory. Rejected tags and unrelated repositories. |
| docker create | Reserved a name, ID, creation time and arguments. Both active process lists stayed empty. Duplicate names failed. Removing an unstarted container left no attempt. |
| docker start and wait | Started once. Wait returned zero. A repeated start and a stale full ID were refused. Name reuse allocated a different ID. |
| docker run | The client upgraded attach and requested wait before start. It printed `skifflet` from echo and `65532` from id. The false command returned exit code 1. |
| docker run -d | A detached sleep ran alongside a foreground invocation. Checked the real cgroup CPU quota, 64 MiB memory limit and 32 tasks. Running removal and a third object failed. |
| docker ps, inspect and rm | Checked created, running and exited states. Creation time and ID survived process cleanup. Removal retired the object. |

This endpoint is opt-in and separate from the [project control trial](../v0240/README.md).
It accepts two retained objects at most, each with one invocation.
Remove an exited object before reusing its name. New objects require
one pinned platform manifest. The command vectors are exactly `true`,
`false`, `echo skifflet`, `id -u` and `sleep 8`. The guest enforces UID
65532, one CPU, 64 MiB, 32 tasks, an offline network namespace and a
read-only root. The trial rejected shell commands, additional environment
variables, host networking, privilege and capability changes, ports,
volumes, restart policies and higher memory requests before creation.

The request profile compares the Docker CLI 29.9.3 create body against
[the observed defaults](../../crates/docker/src/create-defaults.json).
Explicit matching resource limits, user, read-only root and network none
are accepted. The CLI sends an empty JSON object encoded as `e30=` for
anonymous pull. Credentials and arbitrary registry configuration fail.
A missing or denied image never triggers an unrestricted download.

The adapter supports a bounded non-TTY attach. After a confirmed exit,
the controller checks the invocation journal for the approved message
and the adapter sends a multiplexed stdout frame. The wait reply carries
the real exit status. There is no interactive input, general stderr relay
or continuous log stream. Wait and attach use a 35-second polling window.
An ambiguous start is never replayed. The operator can inspect native state.
No Docker Compose plugin, macOS installation or release is qualified.

## Inputs and findings

| Input | Value |
| --- | --- |
| Tested Rust and importer source | `2e270e82096c2239e3f8512a1323fd35b784e0ba` |
| Docker executable SHA-256 | `be24a4c6ba82b1db4f53bc34adc778bbeae12ab3b5bdaeab7d15846c0e5976bc` |
| Linux amd64 manifest | `sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a` |
| Compressed layer | 871,365 bytes |
| Verified normalized tree SHA-256 | `57b7fd025099eafe0706735f17ffc61cb34736639deaf340dc552ddf1d8e1c2c` |

The initial standard BusyBox import failed. The musl pilot exposed a
materialization issue. Copying the executable for every hard link
exceeded the 384 MiB root budget. In the read-only standalone profile
the importer now represents final-layer aliases of earlier regular files
in that same layer as relative links. It never resolves host paths.
Earlier layers and ordinary application imports retain copy accounting.
The budget is unchanged. The first listing also displayed an epoch-based
age. The final build persists creation time at reservation.

The final binary passed two cold imports and two full execution runs
using independent state directories. The second used both phases of
[trial.py](trial.py). All 89 Rust tests and 18 offline importer tests
passed in the guest. The four ledgers including pilots passed SQLite
integrity checks. All 17 objects were retired and all 15 process attempts
were resolved and clean. The other two objects were removed before start.
The guest stayed up. The original firewall hash was verified after each
window. The operator removed the test context, sockets and runtime
directories. No trial services or timers remained.

## Reproduce on a fresh isolated guest

Use the build commands in [the previous trial](../v0240/README.md).
Install the same five executables and verified Docker CLI in
/opt/skifflet-v0250 with root ownership and mode 0555. Install
crates/engine/prepare.py, crates/engine/images.json, [hub.json](hub.json),
[adapter.sh](adapter.sh) and [trial.py](trial.py) with mode 0444.
Reserve unused local identities 65524 for the client and adapter and
65531 for the importer. Use a fresh ledger with no other workload or
project grant. Resolve only auth.docker.io, registry-1.docker.io and
production.cloudfront.docker.com outside the VM. Stage their verified
public IPv4 addresses in a root-owned hosts file in the installation
directory. Do not modify the system hosts file.

```sh
cd /opt/skifflet-v0250
install -d -o 0 -g 65524 -m0750 /run/skifflet-v0250-jobs
install -d -o 65524 -g 65524 -m0700 /run/skifflet-v0250-user /run/skifflet-v0250-standalone
systemd-run --unit=skifflet-v0250 --collect -p Type=exec \
  --setenv=SKIFFLET_JOB_IMAGE=library/busybox@sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a \
  -p RuntimeDirectory=skifflet-v0250 -p RuntimeDirectoryMode=0700 \
  -p StateDirectory=skifflet-v0250 -p StateDirectoryMode=0700 -p UMask=0077 \
  -p LimitCORE=0 -p MemoryMax=2G -p TasksMax=48 -p Restart=no \
  -p BindReadOnlyPaths=/opt/skifflet-v0250/hosts:/etc/hosts \
  /opt/skifflet-v0250/skifflet-engine controller
```

Once ready, configure the isolated context. Preserve the user's default.

```sh
client() {
    setpriv --reuid=65524 --regid=65524 --clear-groups --no-new-privs \
      env -i HOME=/run/skifflet-v0250-user PATH=/usr/bin:/bin \
      DOCKER_CONFIG=/run/skifflet-v0250-user/config ./docker "$@"
}
client context create skifflet-jobs --docker host=unix:///run/skifflet-v0250-standalone/api.sock
sh adapter.sh
```

Run `python3 -IBu trial.py pull` as operator inside an independently
timed HTTPS window restricted to UID 65531 and the three destinations
above, allowing only established replies. Keep DNS blocked. The lab
used expiring address sets, a time limit of at most 120 seconds and
cleanup on both success and failure. Firewall rules are host-specific.
Stop on any import or restoration failure. Check the baseline hash,
worker exit and native image digest before enabling execution.
The marker is an explicit operator assertion. The engine does not
verify the host firewall itself.

```sh
install -m0400 /dev/null /run/skifflet-v0250/execution-enabled
python3 -IBu trial.py run
client context rm skifflet-jobs
systemctl stop skifflet-v0250-standalone skifflet-v0250
```

Check the ledger, timers, listeners and firewall again. Retire only the
trial sockets and empty runtime directories. Retain private evidence
for review. See [ADR 0063](../../docs/adr/0063-docker-pull-create-run.md).
