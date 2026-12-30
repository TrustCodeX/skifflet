# Linux 0.27.0-dev.1 · Docker CLI terminals

This [ADR 0065](../../docs/adr/0065-docker-interactive-terminal.md) trial
uses the unmodified Docker CLI 29.9.3, API 1.56 and a private Unix context
on Debian 13.8 amd64. The engine uses libcontainer 0.9.0. There is no
Docker daemon or default Docker socket. Tested Rust source
`4685fc7c73c8a282a8435463b138b42731c7c7ed`.

## What the client can do

Start a shell as the main workload or enter an existing detached job.
The examples assume the private guest configuration below and a real
local terminal. Run each Docker command under the client identity.
The command after each interactive call runs when the shell exits.

```sh
docker --context skifflet-jobs run -it --name shell alpine:3.22 sh
docker --context skifflet-jobs rm shell

docker --context skifflet-jobs run -d --name worker alpine:3.22 sh -c 'echo synthetic >/tmp/shared; exec sleep 45'
docker --context skifflet-jobs exec -it worker sh
docker --context skifflet-jobs wait worker
docker --context skifflet-jobs rm worker
```

Inside the first shell try `tty`, `id -u` and `stty size`. Inside the
additional shell try `cat /tmp/shared` and `exit 31`. The original
process keeps its own exit status.

| Check | Observation |
| --- | --- |
| Foreground | The client attached before start. The shell reported /dev/pts/0 and UID 65532. The local terminal was restored and the client returned 23. |
| Resizing | A real client PTY changed from 24 rows and 80 columns to 37 and 103 on run, and to 38 and 106 on exec. The remote shells reported the new sizes. |
| Additional shell | The shell read the main process file in /tmp. Its status was 31. The original invocation stayed live and later exited 0. |
| Isolation | The two processes had the same root, mount, PID, network, UTS, IPC and cgroup namespaces. Both were in the same workload leaf with one CPU, 64 MiB and 32 tasks. A simultaneous BusyBox shell could not see the file. |
| Restrictions | Both tasks had UID and GID 65532, empty capability sets, no new privileges and active seccomp filters. Concurrent exec, a stopped target, privilege, root and a command override were refused. |
| Disconnect | Killing the exec client removed the extra shell. Killing the BusyBox foreground client ended its job. The non-interactive echo regression passed. |
| Identity | An additional API test reserved an exec ID and tried it after removing and recreating the original name. The adapter refused it. |

## Boundaries

The engine requires an explicit public standalone grant, terminal policy,
offline operation and a reviewed source and digest pair. It retains at
most two objects and allows a single active terminal per container.
Use `sh` as the sole interactive argument. Exec requires a running
non-TTY job. No reconnect, arbitrary environment, alternate user,
privileged exec, new mount, networking or Compose plugin is covered.
The packaged alpha and macOS are outside the trial.

The controller owns the private PTY and its lease. The adapter forwards
the raw TTY stream without non-TTY frame headers. The display filter
passes printable ASCII, backspace, tab and line endings. It drops escape
sequences. This profile targets line-oriented shells. Input is limited
to 256 KiB and output to 1 MiB. Control-] aborts the relay. A stalled
client may lose output. No shell transcript is retained by the engine.

The terminal-enabled deployment uses a 60-second systemd runtime for
each job, including a detached target. Exec cannot extend the target
lifetime. This differs from the 12-second batch-only profile. The
operator can use the older profile by disabling terminal authorization.
An exec reservation expires after 10 seconds. Started tickets remain
in memory for up to 100 seconds or until the object is removed. A
controller restart invalidates them. At most 32 tickets are retained.

For exec, the controller rechecks the invocation, target process and
manager identity. A short-lived helper starts a libcontainer tenant and
waits for that child. The tenant builder reconstructs the Linux settings.
A pre-exec guard checks namespace identity, cgroup membership, credentials
and privilege restrictions, then installs the original verified seccomp
filter before entering image code. The helper is limited to that session.
The target remains under systemd. The experiment does not qualify arbitrary
process trees, recovery after a host crash or remote terminals.

## Reproduce in an isolated guest

Use an empty test deployment with systemd, cgroup v2 and private,
root-owned offline **copies** of the two verified image directories from
[the previous trial](../v0260/README.md). Do not copy the prior identity,
database or runtime files. No registry access is necessary.

Build the locked workspace for Linux amd64 with
`cargo build --release --locked --workspace`. Use /opt/skifflet-v0270
as the root-owned install directory. Install skifflet, skifflet-engine,
skifflet-docker, skifflet-init, skifflet-net and the original Docker CLI
named docker with mode 0555. Install crates/engine/prepare.py,
crates/engine/images.json, [hub.json](hub.json), [adapter.sh](adapter.sh)
and [trial.py](trial.py) with mode 0444. Reserve UID and GID 65524 for
the dedicated client and adapter. Use a new mode 0700 state directory
/var/lib/skifflet-v0270 with the verified images under images/.

```sh
cd /opt/skifflet-v0270
install -d -o 0 -g 65524 -m0750 /run/skifflet-v0270-jobs
install -d -o 65524 -g 65524 -m0700 /run/skifflet-v0270-user /run/skifflet-v0270-standalone
systemd-run --unit=skifflet-v0270 --collect -p Type=exec \
  '--setenv=SKIFFLET_JOB_IMAGE=*' --setenv=SKIFFLET_OFFLINE=1 \
  -p RuntimeDirectory=skifflet-v0270 -p RuntimeDirectoryMode=0700 \
  -p StateDirectory=skifflet-v0270 -p StateDirectoryMode=0700 -p UMask=0077 \
  -p LimitCORE=0 -p MemoryMax=2G -p TasksMax=48 -p Restart=no \
  -p IPAddressDeny=any /opt/skifflet-v0270/skifflet-engine controller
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
cd /run/skifflet-v0270
cat > reviewed <<'EOF'
library/alpine:3.22 sha256:9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63
library/busybox@sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a
EOF
chmod 0400 reviewed
mv reviewed execution-enabled
cd /opt/skifflet-v0270
client() {
    setpriv --reuid=65524 --regid=65524 --clear-groups --no-new-privs \
      env -i HOME=/run/skifflet-v0270-user PATH=/usr/bin:/bin \
      DOCKER_CONFIG=/run/skifflet-v0270-user/config ./docker "$@"
}
client context create skifflet-jobs --docker host=unix:///run/skifflet-v0270-standalone/api.sock
python3 -IBu trial.py
client context rm skifflet-jobs
systemctl stop skifflet-v0270-standalone skifflet-v0270
```

The harness runs as a lab operator to inspect kernel state, drops privileges
for every Docker call and checks the Docker executable hash. It creates
actual terminal pairs. The stale-handle check alone sends synthetic HTTP
directly under the same client UID. After stopping, verify the ledger,
cgroups, timers, sockets and firewall. Retire only inactive test sockets
and empty runtime directories.

## Audit

On 2026-12-30 all 100 Rust tests and 18 offline importer tests passed in
the guest. Clippy and formatting passed. Two idle sessions ended about
60.5 seconds after client launch, including startup and cleanup. Both
shells reported status 0 after losing the terminal. Exit status alone
cannot distinguish timeout from a voluntary exit. A separate Ctrl+C
check interrupted a foreground sleep and left the shell responsive.

The final binary recorded ten completed main invocations. Including the
two pilot deployments, all 18 objects were retired and all 18 attempts
were exited and clean. All three ledgers passed integrity and foreign key
checks. No test cgroups, service units, timers, console leases or listening
sockets remained. The temporary context was removed and the firewall
hash was unchanged. No new registry access or reboot was needed.
