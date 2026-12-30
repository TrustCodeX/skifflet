# Controller and application failure recovery

**Linux 0.31.0-dev.1** · [Decision](../../docs/adr/0069-installed-controller-recovery.md) · [Install the service](../../packaging/v0310/README.md)

We tested the installed controller with the unmodified Docker CLI 29.9.3
on a Debian 13 amd64 guest with systemd 257, cgroup v2 and no Docker
daemon. We killed the controller and the application separately, then
rebooted the guest once with HTTP still running. The four invocations
below belong to one container ID and one named volume.

| Invocation | Event | Observed exit | Recovery |
| --- | --- | --- | --- |
| 0 | Controller received SIGKILL, taking the HTTP relay with it | 143 | systemd restarted the controller once. It recorded route loss, stopped the verified owner and obtained a new lease after cleanup. |
| 1 | BusyBox httpd received SIGKILL through a pidfd | 137 | The same controller started a new invocation. The per-boot retry budget reached two. |
| 2 | Normal guest reboot with no manual drain | 143 | The journal recorded the automatic drain acknowledgement. The next boot restored the service under a fresh grant. |
| 3 | Docker CLI issued stop | 143 | The container stayed stopped. The operator removed it and verified the retained bytes before emptying and removing the volume. |

After each replacement, GET on `127.0.0.1:18080/index.html` returned
HTTP 200 and the original bytes. The prior invocations had clean exit
records and the previous cgroups were absent at the same-boot checks.
The CLI reported exactly one running container and a cumulative restart
count of three after reboot. The manually stopped Alpine peer kept its
exit code 23 and had only one invocation across both boots.

The trial also verified PID 2 and UID 65532 for the application,
`on-failure:2` exhaustion, successful exit without retry, cancellation
during backoff and rejection of unsupported policies. After revocation,
`docker create` failed and the inventory stayed empty.

The engine remained active and enabled. All eight container objects were retired.
All 13 attempts were clean, each with one history entry. SQLite integrity
and foreign key checks passed. No workload units, cgroups, named volumes,
port leases, test context, Docker adapter, temporary grant or guard timer
remained. The firewall checksum did not change. The controller retains
its local images and audit history.

## Scope

The trial admits at most two jobs, each with a read-only root, UID and
GID 65532, one CPU, 64 MiB and 32 tasks. There is one synthetic volume
at `/data` and one loopback mapping to TCP 8080. No host shares, egress,
personal credentials or registry access are needed. The client and
adapter use a reserved unprivileged account. The controller runs as root.

A controller crash can interrupt traffic. Recovery of a lost publication
replaces the affected invocation under `unless-stopped` and consumes
one retry. A manual stop, missing authority, unclear exit or incomplete
cleanup prevents automatic replacement. The test covers an orderly OS
reboot with an automatic shutdown hook. Hard power loss, disk damage,
upgrading a prior ledger and zero downtime are outside its scope.

## Reproduce

Use a new dedicated VM and follow the [installation procedure](../../packaging/v0310/README.md).
Verify the firewall, boot identity, absence of other workloads, client
hash and both image trees. Check the engine is active, the grant absent
and TCP 18080 free. The reviewed SHA-256 values were

| Artifact | SHA-256 |
| --- | --- |
| Docker CLI | `be24a4c6ba82b1db4f53bc34adc778bbeae12ab3b5bdaeab7d15846c0e5976bc` |
| Alpine 3.22 normalized root | `2a4876befba62eae14726d61e5bda49099e8325c4a4fbf6c98af215be08fc060` |
| BusyBox normalized root | `57b7fd025099eafe0706735f17ffc61cb34736639deaf340dc552ddf1d8e1c2c` |

The [approved manifest list](approved-images) uses the same two local
images as the prior trial. Stage the original client named `docker` and
the matching `skifflet-docker` with mode 0555 in `/opt/skifflet-v0310`.
Install the six files listed after `drain.sh` below from this directory
as root with mode 0444. Inspect all inputs before authorizing execution.

As root, run these phases separately and stop on any unexpected result.
The [bootstrap](boot.sh) checks the reviewed files and firewall, creates
a temporary Docker context, starts the [adapter](adapter.sh) and arms an
independent ten-minute [guard](guard.py) before enabling execution.

```sh
set -eu
umask 077
cd /opt/skifflet-v0310
nft list ruleset | sha256sum >firewall.sha256
sha256sum docker skifflet skifflet-engine skifflet-docker skifflet-init \
  skifflet-net hub.json prepare.py images.json drain.sh adapter.sh \
  approved-images boot.sh guard.py skifflet-v0310-lab.service trial.py >reviewed.sha256
sh boot.sh first
python3 -IBu trial.py retries
python3 -IBu trial.py before
python3 -IBu trial.py faults
```

The [fault phase](trial.py) deliberately kills the installed controller
and then the verified HTTP child. Do this only in the approved guest.
Review the journal, service IDs, workload cgroups and timer. Confirm
the only running container is the test server and the peer is stopped.
Keep the workload running and arm the one-use [boot unit](skifflet-v0310-lab.service).

```sh
test ! -e armed-boot
test ! -e consumed-boot
test ! -e /run/skifflet-v0310/drain
test ! -e /etc/systemd/system/skifflet-v0310-lab.service
test ! -L /etc/systemd/system/skifflet-v0310-lab.service
systemd-analyze verify ./skifflet-v0310-lab.service
install -m0644 skifflet-v0310-lab.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable skifflet-v0310-lab.service
cat /proc/sys/kernel/random/boot_id >armed-boot
sync
```

Recheck guest ownership, sessions, running services and pending jobs.
Reboot only that dedicated guest with explicit authorization. Do not
touch the drain marker or manually start any service. The temporary
unit only authorizes the reviewed images and starts the test tooling.
The permanent unit starts the controller. On the new boot, check the
prior journal and the timer before verifying recovery and removal.

```sh
set -eu
cd /opt/skifflet-v0310
journalctl -b -1 -u skifflet-v0310-drain
test -f consumed-boot
systemctl is-active skifflet-v0310-guard.timer
python3 -IBu trial.py after
test ! -e /run/skifflet-v0310/execution-enabled
sha256sum -c reviewed.sha256
cmp skifflet-v0310-lab.service /etc/systemd/system/skifflet-v0310-lab.service
systemctl disable skifflet-v0310-lab.service
unlink /etc/systemd/system/skifflet-v0310-lab.service
systemctl daemon-reload
setpriv --reuid=65524 --regid=65524 --clear-groups --no-new-privs \
  env -i HOME=/run/skifflet-v0310-user PATH=/usr/bin:/bin \
  DOCKER_CONFIG=/run/skifflet-v0310-user/config ./docker context rm skifflet-jobs
systemctl stop skifflet-v0310-guard.timer skifflet-v0310-standalone
systemctl is-enabled skifflet-v0310
systemctl is-active skifflet-v0310
./skifflet ps --json
./skifflet volume ls --json
test "$(nft list ruleset | sha256sum)" = "$(cat firewall.sha256)"
```

Audit the ledger and remaining units. Remove only the inactive adapter
socket, empty context directories, test files, client and adapter copies,
private trial proof and staging files. Keep the permanent installation,
native sockets and controller state. If interrupted, disarm the boot
grant and revoke execution before inspecting remaining owners. Never
remove a volume or stop an unrelated service based on a name alone.

## Other checks

Formatting and release Clippy with warnings denied passed. The guest
ran 108 Rust tests and 18 importer tests under a dynamic identity with
a private network. The importer suite needed a writable private working
directory for a fixture. Three resolver packet tests passed on the build
host. The cross-linker ignored a deprecated optimization flag.
