# Docker run resources · Linux 0.28.0-dev.1

[ADR 0066](../../docs/adr/0066-docker-run-resources.md) qualifies one
offline standalone profile. The original Docker CLI 29.9.3 talked to the
unprivileged Rust adapter on a private Unix socket in a Debian 13 amd64
VM. There was no Docker daemon. The native controller owned every job,
volume identity and TCP listener.

## What was verified

| Operation | Observation |
| --- | --- |
| Run | BusyBox wrote the exact value of `MESSAGE` to /data/index.html. An HTTP GET through 127.0.0.1:18080 returned 200 with the expected bytes. |
| Inspect and list | The requested port remained distinct from active forwarding. The running row showed 127.0.0.1:18080 to 8080/tcp. After exit, no active port appeared and another socket could bind again. |
| Persistence | After `docker rm web`, Alpine mounted the same local volume read-only, read the exact file and failed a write with a read-only filesystem error. |
| Ownership | A second attachment was refused. A stale ID, a nonempty directory and an empty volume still held by an exited container each blocked removal. Only an operator using the exact ID could retire the empty volume after container removal. |
| Conflict and retry | A real loopback listener blocked start. The object stayed created, no invocation ran and the same object started successfully once the port was free. |
| Refusals | Fifteen create requests covering volume sources, targets, extra mounts, environment, TCP, UDP, host networking, privileged mode and root were refused without changing inventory. |
| Isolation | Kernel views showed UID and GID 65532, a read-only root, a writable nodev, nosuid, noexec mount, a separate network namespace without a default route and one CPU, 64 MiB and 32 tasks in the workload cgroup. |

## Limits

* The operator names one volume in [hub.json](hub.json). The adapter
  accepts `-v NAME:/data`, `:rw` and `:ro`. A missing volume is created
  on the first accepted create. An existing one needs a matching prior
  job receipt. The controller rechecks the ID, device, inode, ownership
  and mode. A pre-existing image target is refused. No host paths,
  anonymous volumes, copy-up, `--mount` or Docker volume management.
* The job profile permits only explicit assignments to authorized keys.
  The trial grants `MESSAGE`. Use synthetic data. Values are retained in
  job history and visible to the private client via inspect. The CLI can
  resolve variables locally and keeps the last repeated `-e` value.
  The wire protocol rejects duplicate keys. The engine never imports its
  own environment.
* The only mapping is `-p 127.0.0.1:18080:8080/tcp`. Publication requires
  separate private-network and loopback permissions. Jobs without a
  mapping stay disconnected. No outbound route or firewall changes.
* Two single-start objects maximum, one volume holder until removal.
  No terminal, restart or pull in this profile. The 12-second job limit
  and 4096-byte file size limit apply to the server, including files in
  the volume. The file limit does not bound total disk use. Use a
  disposable guest and trusted short commands only. No upgrade of a
  previous database or packaged release was tested.

## Reproduce in an isolated guest

Use an empty test deployment with systemd, cgroup v2 and private,
root-owned offline **copies** of the two verified image directories from
[the previous trial](../v0260/README.md). Do not copy the prior identity,
database or runtime files. No registry access is necessary.

Build the locked workspace for Linux amd64 with
`cargo build --release --locked --workspace`. Use /opt/skifflet-v0280
as the root-owned install directory. Install skifflet, skifflet-engine,
skifflet-docker, skifflet-init, skifflet-net and the original Docker CLI
named docker with mode 0555. Install crates/engine/prepare.py,
crates/engine/images.json, [hub.json](hub.json), [adapter.sh](adapter.sh)
and [trial.py](trial.py) with mode 0444. Reserve UID and GID 65524 for
the dedicated client and adapter. Use a new mode 0700 state directory
/var/lib/skifflet-v0280 with the verified images under images/.

```sh
cd /opt/skifflet-v0280
install -d -o 0 -g 65524 -m0750 /run/skifflet-v0280-jobs
install -d -o 65524 -g 65524 -m0700 /run/skifflet-v0280-user /run/skifflet-v0280-standalone
systemd-run --unit=skifflet-v0280 --collect -p Type=exec \
  '--setenv=SKIFFLET_JOB_IMAGE=*' --setenv=SKIFFLET_OFFLINE=1 \
  -p RuntimeDirectory=skifflet-v0280 -p RuntimeDirectoryMode=0700 \
  -p StateDirectory=skifflet-v0280 -p StateDirectoryMode=0700 -p UMask=0077 \
  -p LimitCORE=0 -p MemoryMax=2G -p TasksMax=48 -p Restart=no \
  -p IPAddressDeny=any -p 'IPAddressAllow=127.0.0.1/32 10.42.0.0/23' /opt/skifflet-v0280/skifflet-engine controller
# Once the native job socket is ready
sh adapter.sh
./skifflet images --json
```

Compare both canonical names, platform digests and normalized tree hashes
with the reviewed inventory. Stop on any difference. Install a root-owned
execution marker with the two reviewed pairs and configure the isolated
client. Keep the operator's Docker configuration untouched.

```sh
umask 077
cd /run/skifflet-v0280
cat > reviewed <<'EOF'
library/alpine:3.22 sha256:9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63
library/busybox@sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a
EOF
chmod 0400 reviewed
mv reviewed execution-enabled
cd /opt/skifflet-v0280
client() {
    setpriv --reuid=65524 --regid=65524 --clear-groups --no-new-privs \
      env -i HOME=/run/skifflet-v0280-user PATH=/usr/bin:/bin \
      DOCKER_CONFIG=/run/skifflet-v0280-user/config ./docker "$@"
}
client context create skifflet-jobs --docker host=unix:///run/skifflet-v0280-standalone/api.sock
python3 -IBu trial.py
client context rm skifflet-jobs
systemctl stop skifflet-v0280-standalone skifflet-v0280
```

The operator reads kernel state and manages the empty volume. Every
Docker call drops privileges. Use a fresh state directory for the
script. It refuses existing volumes and removes only its own test file
and empty volume. On any failure, inspect the job and volume before
retrying. After stopping, check for leftover units, listeners, sockets
and cgroups before retiring inactive sockets and empty runtime directories.

## Audit

The workspace passed formatting, Clippy with warnings denied, 102 Rust
tests and 18 importer tests. The Linux linker reported an ignored
deprecated optimization setting. The original Docker binary and the
two image digests were checked before the trial.

The first pilot created the only volume. A background shell tried to
open /dev/null and failed. A subsequent standalone timeout reached the
outer systemd deadline. The final command keeps a shell as PID 1 and
runs httpd in the foreground under a seven-second timeout. It checks
the expected child status of 143 and returns 0. The read-only test
uses redirection to distinguish a filesystem error from a blocked
timestamp syscall. Cleanup uses unlink on the verified file because
the Alpine rm applet tried a restricted metadata syscall.

The final sequence ran against the same checked volume ID as the pilots,
with a distinct message. It passed all five invocations, including the
expected read-only denial. Across all pilots and the final run, 26 objects
were retired and all 22 attempts reached a clean exited state. The ledger
passed integrity and foreign key checks. No volume, workload cgroup,
test unit, timer, context or listening socket remained. The firewall
checksum matched the initial value. No registry request, reboot, merge
or release was required.
