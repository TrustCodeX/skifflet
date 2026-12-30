# Linux 0.26.0-dev.1 · Public Hub jobs through the Docker CLI

On 2026-12-30 the unmodified Docker CLI 29.9.3 negotiated API 1.56
with the standalone adapter on Debian 13.8 amd64, kernel
6.12.122+deb13-amd64. There was no Docker daemon or default Docker
socket. The trial used a private client context and an empty image store.
The native controller owns import, reservations, process launch and exit.

## What worked

| Operation | Evidence |
| --- | --- |
| Pull by tag | The client pulled Alpine 3.22. The controller verified the selected Linux amd64 revision against the local inventory. |
| Pull by platform digest | The same build pulled BusyBox 1.37.0-musl. Both digests matched independent selections from the official Hub indexes. |
| Custom arguments | BusyBox printf preserved spaces, a literal shell expression, a wildcard and an option-like argument. Inspect preserved the argument vector. |
| Explicit shell | Alpine sh printed `uid=65532` without a newline, wrote `synthetic error` to stderr and exited 37. The client and inspect agreed. |
| Create and start | Revoking one reviewed pair after create prevented start. Reinstating it permitted one invocation. Duplicate names, repeated start and stale IDs failed. |
| Detached and foreground | One BusyBox sleep ran alongside an Alpine command. Checked the actual CPU, memory and task controls. A third reservation and removing a running object failed. |
| Bounds | A 5,000-byte printf returned 4,096 bytes and status 1. A detached 25-second sleep hit the 12-second service deadline and returned 137. |
| Isolation | Rejected another registry, a mismatched repository and digest, oversized or control-bearing arguments, privilege, root, environment changes, ports, mounts, extra capabilities, host networking, restart and raised memory. |

The engine accepts new public repository names without rebuilding or adding
an image-specific command table. The live test covered **two official images**.
Namespaced references were tested offline. The native importer still limits
archive formats, platforms, sizes, image settings and executable resolution.
The operator must trust image code and the local client. A digest identifies
content without establishing who authored it.

## Client example

Use a prepared guest and a private Docker configuration. Keep the same
configuration and context in both phases. Never use a personal login.

```sh
docker --context skifflet-jobs pull alpine:3.22
# The operator restores the firewall and approves the selected revision.
docker --context skifflet-jobs run --name hello alpine:3.22 echo 'Hello Skifflet'
docker --context skifflet-jobs rm hello
docker --context skifflet-jobs run --name shelltest alpine:3.22 sh -c 'id && uname -a'
docker --context skifflet-jobs rm shelltest
```

Use the reference that was imported. The inventory binds one canonical
source per revision. Rebinding a tag to different content fails. A miss
cannot trigger a successful implicit download during execution. A new
pull requires an empty object list and the operator returning to import
mode. A policy with explicit repositories or mandatory digests can further
restrict the example.

The job endpoint supports two retained objects and one invocation per
object. Remove an exited container to free its slot. Custom argv requires
a nonempty program. The policy limits the array to 32 entries, 256 bytes
per argument and 1,024 bytes of JSON. It rejects control characters.
An explicit shell interprets its own script. Each job runs offline as
65532:65532 with a read-only root, one CPU, 64 MiB and 32 tasks.

The launcher gives the container two private file descriptors. An OCI
file-size limit caps each at 4 KiB. The adapter returns the recorded
bytes after cleanup in stdout then stderr frames. It does not preserve
interleaving, provide a live stream or support stdin and PTYs. Operators
should treat arguments and output as retained evidence and avoid secrets.
The original Compose plugin, other Docker clients, macOS and the public
alpha package are outside this trial.

## Reproduce in a disposable guest

Tested source `6e0cce1331138b1ddbaffc0b866d1ac6885736c4`.
Build the locked workspace for Linux amd64 with `cargo build --release
--locked --workspace`. Install skifflet, skifflet-engine, skifflet-docker,
skifflet-init, skifflet-net and the [original Docker CLI](../v0230/README.md)
as docker in a fresh root-owned /opt/skifflet-v0260 with mode 0555.
The helper binaries are measured at startup and are unused by these
standalone jobs. Use mode 0444 for crates/engine/prepare.py,
crates/engine/images.json, [hub.json](hub.json), [adapter.sh](adapter.sh)
and [trial.py](trial.py). The harness verifies the Docker CLI SHA-256.

Reserve unused identities 65524 for the adapter and client and 65531
for the importer. Keep the guest firewall closed by default. Resolve
auth.docker.io, registry-1.docker.io and production.cloudfront.docker.com
outside the guest and place only those names and their verified public
IPv4 addresses in a root-owned hosts file in the install directory.
The bind below is private to the controller. Start with fresh state.

```sh
cd /opt/skifflet-v0260
install -d -o 0 -g 65524 -m0750 /run/skifflet-v0260-jobs
install -d -o 65524 -g 65524 -m0700 /run/skifflet-v0260-user /run/skifflet-v0260-standalone
systemd-run --unit=skifflet-v0260 --collect -p Type=exec \
  '--setenv=SKIFFLET_JOB_IMAGE=*' \
  -p RuntimeDirectory=skifflet-v0260 -p RuntimeDirectoryMode=0700 \
  -p StateDirectory=skifflet-v0260 -p StateDirectoryMode=0700 -p UMask=0077 \
  -p LimitCORE=0 -p MemoryMax=2G -p TasksMax=48 -p Restart=no \
  -p BindReadOnlyPaths=/opt/skifflet-v0260/hosts:/etc/hosts \
  /opt/skifflet-v0260/skifflet-engine controller
# Wait for the native jobs socket.
sh adapter.sh
client() {
    setpriv --reuid=65524 --regid=65524 --clear-groups --no-new-privs \
      env -i HOME=/run/skifflet-v0260-user PATH=/usr/bin:/bin \
      DOCKER_CONFIG=/run/skifflet-v0260-user/config ./docker "$@"
}
client context create skifflet-jobs --docker host=unix:///run/skifflet-v0260-standalone/api.sock
```

The wildcard selects the public job profile. Repository access still
depends on the separate Hub policy. An exact platform reference retains
the [fixed command grant](../v0250/README.md). An absent job setting
leaves the endpoint disabled.

Run `python3 -IBu trial.py pull` as operator inside a temporary HTTPS
window for the importer UID and the three approved destinations only.
Use expiring addresses, established replies only, no guest DNS and a hard
limit of 120 seconds. Always close the window, including on failure.
Verify the original firewall hash and worker exit. Compare
`./skifflet images --json` against independently reviewed platform
digests. Stop on any drift. The harness deliberately fails if the
mutable Alpine tag has moved.

Only after these checks, install a root-owned mode 0400 execution marker.
Each line authorizes one canonical source and verified platform digest.
The controller checks this file on create and start. The operator is
responsible for firewall verification. The tested values were

```sh
umask 077
cd /run/skifflet-v0260
cat > reviewed <<'EOF'
library/alpine:3.22 sha256:9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63
library/busybox@sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a
EOF
chmod 0400 reviewed
mv reviewed execution-enabled
cd /opt/skifflet-v0260
python3 -IBu trial.py run
client context rm skifflet-jobs
systemctl stop skifflet-v0260-standalone skifflet-v0260
```

Check the ledger, listeners, timers and firewall again. Retire only
inactive trial sockets and empty directories. Preserve private evidence.
The cold import and two execution passes, including additional manual
checks, left all 24 objects retired and 22 attempts exited and clean.
Two objects were removed before start. SQLite integrity and foreign keys
passed. The firewall hash matched the original and no trial services,
timers or listeners remained. All 98 Rust tests and 18 offline Python
tests passed on the guest. See [ADR 0064](../../docs/adr/0064-public-docker-jobs.md).
