# Long-lived Docker services · Linux 0.29.0-dev.1

[ADR 0067](../../docs/adr/0067-docker-standalone-services.md) extends
[the short job profile](../v0280/README.md) on a dedicated Linux guest.
Use the original Docker CLI 29.9.3 with a private context. The native
Skifflet controller owns storage, listeners and the systemd lifecycle.

## Try it

After the setup below, use the isolated client function in the guest.
Choose either this interactive walkthrough or the automated trial on a
fresh deployment. This walkthrough intentionally retains both volumes.

```sh
jobs_client() { client --context skifflet-jobs "$@"; }
image=busybox@sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a
jobs_client run --name seed -v demo-assets:/assets -e ASSET=assets-v1 \
  alpine:3.22 sh -c 'printf "%s" "$ASSET" > /assets/index.html'
jobs_client rm seed
jobs_client run -d --name web \
  -v demo-data:/data -v demo-assets:/assets:ro \
  -e MESSAGE=live -e LABEL=skifflet \
  -p 127.0.0.1:18080:8081/tcp -p 127.0.0.1:18081:8080/tcp \
  "$image" sh -c 'printf "%s" "$LABEL=$MESSAGE" > /data/index.html || exit 2; httpd -f -p 8080 -h /data | httpd -f -p 8081 -h /assets'
jobs_client ps
jobs_client inspect web
curl -fsS http://127.0.0.1:18080/index.html
curl -fsS http://127.0.0.1:18081/index.html
jobs_client stop web
jobs_client wait web
jobs_client rm web
```

## Scope

* The [operator policy](hub.json) grants named volumes by destination,
  environment keys and explicit loopback host/target pairs. The trial
  grants two mounts and four possible pairs. Each request may include
  at most two distinct named volumes and two distinct TCP mappings.
  Bind paths, arbitrary targets, anonymous storage, UDP, automatic
  ports, wildcard addresses and additional Docker options are refused.
* Each volume requires a new target in the image. Identity checks and
  exclusive attachment last through removal, including read-only mounts.
  A retained volume may be mounted by a replacement after removal.
  Only the native operator can remove an unused empty volume by ID.
  No automatic copy-up, shared writers or Docker volume administration.
* The client can resolve environment values on its own machine. Use
  synthetic values only. Explicit assignments can appear in inspect
  and durable job history. Up to 16 keys, 256 bytes per assignment
  and 1024 bytes of encoded environment are allowed.
* The service grant applies only to non-TTY requests with both output
  streams detached at creation. The controller omits the batch runtime
  deadline. The launch deadline, systemd stop escalation, startup
  reconciliation and output limits remain. A wait request does not
  control service lifetime. Four waiters can use the adapter concurrently,
  leaving worker slots for stop. Stop supports the default request only.
  The original terminal and single-volume grants remain separate.
* At most two standalone objects. One start per object, no automatic
  restart. Each workload runs as 65532 with a read-only image, one CPU,
  64 MiB and 32 tasks. The 4096-byte file size limit includes output
  files on volumes. Total disk usage remains unbounded. This profile
  requires trusted workloads and a disposable guest.

## Reproduce in an isolated guest

Use an empty test deployment with systemd, cgroup v2 and private,
root-owned offline **copies** of the two verified image directories from
[the public image trial](../v0260/README.md). Do not copy the prior identity,
database or runtime files. No registry access is necessary.

Build the locked workspace for Linux amd64 with
`cargo build --release --locked --workspace`. Use /opt/skifflet-v0290
as the root-owned install directory. Install skifflet, skifflet-engine,
skifflet-docker, skifflet-init, skifflet-net and the original Docker CLI
named docker with mode 0555. Install crates/engine/prepare.py,
crates/engine/images.json, [hub.json](hub.json), [adapter.sh](adapter.sh),
[guard.py](guard.py) and [trial.py](trial.py) with mode 0444. Reserve UID and GID 65524 for
the dedicated client and adapter. Use a new mode 0700 state directory
/var/lib/skifflet-v0290 with the verified images under images/.

```sh
cd /opt/skifflet-v0290
install -d -o 0 -g 65524 -m0750 /run/skifflet-v0290-jobs
install -d -o 65524 -g 65524 -m0700 /run/skifflet-v0290-user /run/skifflet-v0290-standalone
systemd-run --unit=skifflet-v0290 --collect -p Type=exec \
  '--setenv=SKIFFLET_JOB_IMAGE=*' --setenv=SKIFFLET_OFFLINE=1 \
  -p RuntimeDirectory=skifflet-v0290 -p RuntimeDirectoryMode=0700 \
  -p StateDirectory=skifflet-v0290 -p StateDirectoryMode=0700 -p UMask=0077 \
  -p LimitCORE=0 -p MemoryMax=2G -p TasksMax=48 -p Restart=no \
  -p IPAddressDeny=any -p 'IPAddressAllow=127.0.0.1/32 10.42.0.0/23' /opt/skifflet-v0290/skifflet-engine controller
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
cd /run/skifflet-v0290
cat > reviewed <<'EOF'
library/alpine:3.22 sha256:9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63
library/busybox@sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a
EOF
chmod 0400 reviewed
mv reviewed execution-enabled
cd /opt/skifflet-v0290
client() {
    setpriv --reuid=65524 --regid=65524 --clear-groups --no-new-privs \
      env -i HOME=/run/skifflet-v0290-user PATH=/usr/bin:/bin \
      DOCKER_CONFIG=/run/skifflet-v0290-user/config ./docker "$@"
}
client context create skifflet-jobs --docker host=unix:///run/skifflet-v0290-standalone/api.sock
systemd-run --unit=skifflet-v0290-guard --collect --on-active=10min \
  --timer-property=AccuracySec=1s /usr/bin/python3 -IB /opt/skifflet-v0290/guard.py
systemctl is-active skifflet-v0290-guard.timer
python3 -IBu trial.py
```

The operator starts an independent ten-minute guard before launching
workloads. On expiry it withdraws execution authority, stops the adapter
and asks systemd to stop units associated with live ledger records and
the exact engine executable. It never deletes volumes. If the trial
fails, inspect the ledger and processes before retrying. Only after
verifying empty job, port and volume inventories, remove the temporary
context and stop the trial units.

```sh
client context rm skifflet-jobs
systemctl stop skifflet-v0290-guard.timer skifflet-v0290-standalone skifflet-v0290
```

Verify the absence of listeners before retiring stale test sockets and
empty runtime directories. Check the ledger, cgroups, timers and firewall.
Keep the prior guest deployments separate.

## Evidence

The isolated Debian 13 amd64 guest ran the original client against the
private Skifflet adapter. No Docker daemon or registry was involved.
The final run reused the two verified volume IDs created during the
pilots. The fresh deployment entry point seeds the assets first.

| Check | Result |
| --- | --- |
| HTTP routing | BusyBox returned HTTP 200 with `assets-v1` via 18080 to 8081 and `skifflet=live` via 18081 to 8080. Both responded beyond 12 and 75 seconds and after stopping the other container. |
| Service lifetime | The service had an infinite systemd runtime limit. A concurrent Alpine worker handled TERM and returned 0 to a Docker wait client connected for 80 seconds. A foreground sleep still hit its batch deadline and returned 137. |
| Stop | The BusyBox shell pipeline needed forced termination after the stop grace period. Docker wait reported 137. Both listeners were released. Graceful shutdown depends on the PID 1 command handling TERM. |
| Isolation | Kernel state showed a separate network namespace without a default route, user and group 65532, one CPU, 64 MiB, 32 tasks and a read-only root. The two mounts were nodev, nosuid and noexec. Only /data was writable in the HTTP service. |
| Storage | Overlapping attachments were refused. Replacement containers read both files with their original volume IDs after removal. Writing through /assets:ro failed. Removal with a wrong ID, remaining content or a live reference failed. |
| Failure cases | Sixteen invalid create requests left inventory unchanged. An occupied second port failed start, released the first reservation and left the same container eligible for a successful retry. |

Workspace formatting and Clippy with warnings denied passed. The six
Linux test binaries passed 104 Rust tests in total. The final adapter
rerun accounts for 22 of those tests. The importer passed 18 tests in
the guest and three resolver packet tests passed on the build host.
The cross-linker warned that a deprecated optimization flag was ignored.

All 13 objects across the pilots and the final sequence were retired.
The 13 attempts reached a clean exited state, including the expected
nonzero statuses. SQLite integrity and foreign key checks passed. Both
trial volumes were removed. The private context, transient units, timer,
workload cgroups, listeners and runtime sockets were gone. The firewall
checksum was unchanged. There was no reboot or release.
