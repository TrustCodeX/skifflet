# Installed Docker adapter and persistent policy trial

**Linux 0.32.0-dev.1** · [ADR 0070](../../docs/adr/0070-installed-docker-adapter-and-execution-policy.md) · [Installation and policy format](../../packaging/v0320/README.md)

The original Docker CLI 29.9.3 used the private `skifflet` context on
Debian 13 amd64 with systemd 257, cgroup v2 and no Docker daemon.
The adapter and controller were installed as separate services.
The operator changed a root-owned policy without restarting the
controller. A normal guest reboot tested the persisted state.

## Results

| Check | Observation |
| --- | --- |
| Initial installation | Controller running, Docker API available after the identity correction below, no execution grant. Creation was denied. |
| Identity boundary | The client could not reach the native sockets, read policy or modify context files. Even the socket owner was rejected as a Docker client. The adapter had no effective or bounding capabilities. |
| Invalid authority | Missing, symlinked, malformed, incomplete, oversized, wrong-mode and wrong-digest grants denied creation. |
| Exact matching | The demo returned `uid=65532 gid=65532`. A different image, shell, extra argument, init or mount was refused. A changed volume mode or omitted publication could not allocate the HTTP job. |
| Revocation after create | The original CLI could no longer start the object. No invocation was recorded. Inspect and removal still worked under malformed policy. |
| Adapter restart | The same persistent context negotiated client 29.9.3 and server 0.32.0-dev.1. |
| Guest reboot | Both installed services started. The trial policy was byte-for-byte unchanged. The controller recovered one HTTP invocation under the same container and volume IDs. The manually stopped Alpine peer remained exited with code 23. |
| Live revocation | HTTP still returned the expected bytes. Stop, wait and removal worked with no policy. A narrowly scoped cleanup command later verified and unlinked the synthetic file. |
| Final policy | Only foreground `alpine:3.22 id` against the reviewed manifest was authorized. The test removed its stopped container and left the inventory empty. |

The first adapter unit used a numeric systemd user without a local
account. The guest returned `217/USER`. The corrected controller creates
the socket directory before adapter startup. The adapter unit uses
`setpriv` to drop to the reserved identity and clear capabilities before
executing the binary. Both corrected unit files were installed in place,
verified by systemd and exercised across reboot. The full first-install
script was not rerun from scratch after that correction.

The audit found seven retired objects, including one never started,
and seven clean invocations with matching history rows. SQLite integrity
and foreign key checks passed. No workload units, cgroups, named volumes,
unreleased attachments, HTTP listeners, guard units or trial files were
left behind. Both services remained active and enabled. The prior
installation stayed separate and locked. The firewall checksum matched
on both boots.

The Linux guest passed 111 Rust and 18 importer tests. Three resolver
packet tests passed on the build host. Formatting and release Clippy
with warnings denied passed. The cross-linker ignored a deprecated
optimization flag.

## Reproduce in a disposable guest

Use a fresh [installed preview](../../packaging/v0320/README.md).
Verify both image manifests and normalized roots, the original CLI hash,
the firewall, the two reserved identities and the absence of unrelated
work. Do not reuse a live deployment or overwrite an operator policy.
The [trial policy](trial.json) temporarily grants specific synthetic file
operations, an HTTP server and a stoppable peer. The final policy is
the single [demo rule](../../packaging/v0320/demo.json).

Use at most two jobs as UID and GID 65532, each with a read-only root,
one CPU, 64 MiB and 32 tasks. Only `boot-data` at `/data` and TCP
`127.0.0.1:18080:8080` are in scope. Keep egress blocked and exclude
credentials and host shares. No registry access is required.

Run these steps as root from the reviewed validation directory.
The independent [timer](skifflet-v0320-guard.timer) runs on both boots.
After 12 minutes it [revokes the test policy](guard.py) and requests
stops only for active invocations with matching engine paths. It does
not create or restore grants. Stop and inspect any unexpected result.

```sh
set -eu
test ! -e /etc/skifflet-v0320/execution.json
test ! -e /etc/systemd/system/skifflet-v0320-guard.timer
test ! -e /etc/systemd/system/skifflet-v0320-guard.service
install -m0400 trial.py trial.json guard.py /opt/skifflet-v0320/
systemd-analyze verify ./skifflet-v0320-guard.service ./skifflet-v0320-guard.timer
install -m0644 skifflet-v0320-guard.service skifflet-v0320-guard.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now skifflet-v0320-guard.timer
python3 -IBu /opt/skifflet-v0320/trial.py admission
sh peers.sh
systemctl restart skifflet-v0320-docker
/opt/skifflet-v0320/client version
python3 -IBu /opt/skifflet-v0320/trial.py before
/opt/skifflet-v0320/client ps -a
```

Verify the guest is free of unrelated jobs and sessions. Check that only
the trial HTTP service is running and its peer is stopped. With specific
authorization, reboot only that guest. Do not rewrite policy, recreate
the context, or manually start the engine or adapter. After reconnecting,
check the changed boot identity, service journal and guard timer. From
the same reviewed validation directory, run

```sh
set -eu
systemctl is-active skifflet-v0320 skifflet-v0320-docker skifflet-v0320-guard.timer
cmp /etc/skifflet-v0320/execution.json trial.json
/opt/skifflet-v0320/client ps -a
python3 -IBu /opt/skifflet-v0320/trial.py after
cmp /etc/skifflet-v0320/execution.json /etc/skifflet-v0320/demo.json
sh peers.sh
/opt/skifflet-v0320/client ps -a
/opt/skifflet-v0320/skifflet volume ls --json
```

After checking the trial files and ownership, disable the temporary
timer with `systemctl disable --now skifflet-v0320-guard.timer`. Compare
the two installed guard units to their sources before unlinking them
and reloading systemd. Audit the ledger, cgroups, sockets and firewall.
Remove only the three staged trial files and the private
`/var/lib/skifflet-v0320/before.json` proof. Keep the permanent client,
context and services. If the run is interrupted, revoke the active
policy before investigating remaining owners.
