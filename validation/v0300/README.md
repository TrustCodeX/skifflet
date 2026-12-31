# Service recovery with the original Docker CLI

Linux 0.30.0-dev.1 implements [ADR 0068](../../docs/adr/0068-standalone-restart-and-init.md)
in an isolated deployment. The Docker CLI talks to the standalone adapter
on a private Unix socket. Skifflet records every invocation under one
container ID. The adapter and systemd workload units never retry a job.

## Observations

The test used the unmodified Docker CLI 29.9.3 on a Debian 13 amd64 VM
without a Docker daemon. The guest rebooted once. [The trial](trial.py)
compares CLI output, the native inventory, cgroups, HTTP responses and
read-only ledger queries across the two kernel boot IDs.

| Check | Result |
| --- | --- |
| Foreground Alpine with `--init` | Exact stdout showed PID 2 and UID 65532. Stderr was empty. |
| Detached `exit 42` with `on-failure:2` | Three distinct invocations, one container ID, restart count 2 and final `docker wait` result 42 |
| Successful exit with the same policy | One invocation and no retry |
| `always`, bare `on-failure` and `on-failure:3` | All refused before allocation |
| Stop during `restarting` | No successor after the retry delay |
| Manual stop with a TERM trap | The child returned 23. Its stopped state and exit code survived reboot. |
| BusyBox HTTP with `unless-stopped` | Orderly drain returned 143. The new boot restored the same container and volume with one new invocation. GET returned 200 and the original bytes. |
| Final stop and removal | No restart. The data survived container removal. The trial verified and unlinked its file, then removed the empty volume by ID. |

The first pilot installed the dynamically linked GNU init. It exited
255 inside Alpine, which lacks that loader. The pilot was retired and a
fresh deployment used the static init described below. The main ledger
includes exploratory runs as well as the final cases. All 10 objects
were retired and all 15 invocations reached a clean exited state. The
separate pilot ledger contained one retired object and one clean exit.
Both passed integrity and foreign key checks. No attachments, test
volumes, cgroups, workload units, client contexts, sockets, guard timers
or boot hooks remained active. The firewall checksum was unchanged.

The build passed formatting and release Clippy with warnings denied.
107 Linux Rust tests, 18 importer tests and three resolver packet tests
passed. The cross-linker ignored a deprecated optimization flag.

## Behavior and limits

* Both grants in [hub.json](hub.json) require the service profile.
  Restart policies apply to detached non-terminal requests. Init also
  works in the foreground without a TTY. The default remains no restart.
* The controller delays same-boot retries by one and two seconds.
  Even `unless-stopped` has a two-retry budget per boot. A successful
  boot recovery increments `RestartCount` and resets the retry budget.
  `on-failure:1` and `on-failure:2` never cross boots.
* Only a service running at a confirmed operator drain can recover on
  a new boot. Its policy must be `unless-stopped`. A fresh execution
  grant, the original image and volume identity and an available port
  are required. This does not cover sudden power loss or install a
  permanent boot service.
* The static init forwards TERM to its direct child and reports the
  child status. Applications must handle their own descendants. The
  existing forced-stop fallback remains available.
* Use trusted synthetic workloads only. At most two containers run
  as 65532 with read-only roots, one CPU, 64 MiB and 32 tasks each.
  The only named volume is `boot-data` at `/data`. The only publication
  is `127.0.0.1:18080:8080/tcp`. The guest blocks egress. The workloads
  have no default route. No credentials, registry access or host shares
  are involved. The [previous storage limits](../v0290/README.md#scope)
  still apply.

## Reproduce on a dedicated guest

Use a new deployment with systemd and cgroup v2. Do not upgrade an
existing ledger. Reserve UID and GID 65524 for the client and adapter.
Build the locked workspace for Linux amd64. Install the **musl** init
even when the other binaries target GNU.

```sh
cargo build --locked --release --workspace
CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER=rust-lld \
  cargo build --locked --release --target x86_64-unknown-linux-musl \
  -p skifflet-init --bin skifflet-init
file target/x86_64-unknown-linux-musl/release/skifflet-init
```

Verify the init is static. Install it alongside `skifflet`, `skifflet-engine`,
`skifflet-net`, `skifflet-docker` and the original `docker` with mode 0555
under root-owned `/opt/skifflet-v0300`. Install `crates/engine/prepare.py`,
`crates/engine/images.json` and the files in this directory with mode
0444. Place private copies of the [reviewed offline images](../v0260/README.md)
in `/var/lib/skifflet-v0300/images` under a new mode 0700 state directory.
Verify both digests and normalized trees against the reviewed inventory.
Check the firewall, guest identity and absence of other workloads first.

As root in that guest, review [boot.sh](boot.sh). On the initial boot
run only its setup section, starting with the private runtime directories.
It creates an isolated context, starts the controller and adapter and
arms an independent ten-minute [guard](guard.py) before activation.
Run each phase separately, stopping on any error.

```sh
set -eu
umask 077
cd /opt/skifflet-v0300
test ! -e /run/docker.sock
test ! -e /etc/systemd/system/skifflet-v0300-lab.service
test ! -e armed-boot
test ! -e consumed-boot
sed -n '/^install -d -o 65524/,$p' boot.sh | sh -eu
python3 -IBu trial.py retries
python3 -IBu trial.py before
python3 -IBu trial.py drain
```

The trial runs the equivalent of these commands through the dedicated
context. They illustrate the test and should not be run a second time.

```sh
docker --context skifflet-jobs run -d --name failed --init \
  --restart=on-failure:2 alpine:3.22 sh -c 'exit 42'
docker --context skifflet-jobs wait failed
docker --context skifflet-jobs inspect failed
docker --context skifflet-jobs run -d --name web --init \
  --restart=unless-stopped -v boot-data:/data:ro \
  -p 127.0.0.1:18080:8080/tcp \
  busybox@sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a \
  httpd -f -p 8080 -h /data
```

After confirming drain, arm the one-use [unit](skifflet-v0300-lab.service)
in the same root shell. It consumes the marker only on a changed boot,
checks the captured hashes and recreates the guard and activation.

```sh
nft list ruleset | sha256sum >firewall.sha256
sha256sum docker skifflet skifflet-engine skifflet-docker skifflet-init \
  skifflet-net hub.json approved-images boot.sh adapter.sh guard.py \
  trial.py skifflet-v0300-lab.service >reviewed.sha256
install -m0644 skifflet-v0300-lab.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable skifflet-v0300-lab.service
cat /proc/sys/kernel/random/boot_id >armed-boot
sync
```

Recheck that the dedicated guest is idle and approved for reboot.
Reboot only that guest. After it returns, check the unit journal and
guard before running the last phase. Do not manually restart the service.

```sh
set -eu
cd /opt/skifflet-v0300
systemctl is-active skifflet-v0300-guard.timer
test -f consumed-boot
python3 -IBu trial.py after
cmp skifflet-v0300-lab.service /etc/systemd/system/skifflet-v0300-lab.service
systemctl disable skifflet-v0300-lab.service
unlink /etc/systemd/system/skifflet-v0300-lab.service
systemctl daemon-reload
setpriv --reuid=65524 --regid=65524 --clear-groups --no-new-privs \
  env -i HOME=/run/skifflet-v0300-user PATH=/usr/bin:/bin \
  DOCKER_CONFIG=/run/skifflet-v0300-user/config ./docker context rm skifflet-jobs
systemctl stop skifflet-v0300-guard.timer skifflet-v0300-standalone skifflet-v0300
test "$(nft list ruleset | sha256sum)" = "$(cat firewall.sha256)"
```

Check for remaining listeners, units and cgroups before removing the
two inactive Unix sockets and empty runtime directories. Audit the
ledger before discarding the isolated deployment. If interrupted, revoke
the grant, disarm the temporary unit and inspect remaining invocations
and volume ownership before cleanup. Never remove unrelated state.
