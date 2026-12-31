# Installed Docker endpoint and execution policy

This Linux amd64 preview installs a versioned offline controller and a
separate Docker API adapter. Installation starts with execution denied.
The operator can change the policy while both services are running.

## Install in a dedicated guest

Use the [previous build procedure](../v0310/README.md#first-install)
with the current workspace. Include `skifflet-docker` from the same
release build and the original Docker CLI 29.9.3 named `docker` in the
root-owned binary input directory. Use a static musl `skifflet-init`.
Prepare private copies of the two verified [offline image directories](../../validation/v0310/README.md#reproduce).
Use Bash for the build instructions. Check the CLI hash against the
installer and the normalized trees against the previous report.

Reserve UID and GID 65522 and 65523 exclusively for this deployment.
The installer refuses assigned identities, existing deployment paths,
existing unit names and the default Docker daemon socket. Keep the
guest offline, with no personal credentials or shared folders. Run
as root from the staged checkout on a systemd host with cgroup v2.

```sh
sh packaging/v0320/install.sh /path/to/input /path/to/images
systemctl is-enabled skifflet-v0320 skifflet-v0320-docker
cd /opt/skifflet-v0320
./client version
./client context show
./client ps -a
```

The CLI wrapper drops to UID 65522 with an empty environment and uses
the dedicated read-only context stored under `/etc/skifflet-v0320-client`.
It runs the original Docker binary with `--context skifflet`. It does not
change any existing Docker configuration. Treat wrapper access as local
operator access. Do not add a blanket sudo rule for arbitrary CLI flags.

The Docker socket lives at `/run/skifflet-v0320-standalone/api.sock`.
Its parent is searchable by GID 65522. The adapter checks client UID
65522 on each connection. The [adapter service](skifflet-v0320-docker.service)
uses setpriv to become UID 65523 with primary group 65522, supplementary
group 65523 and an empty capability bounding set. Only the adapter UID
may use the separate jobs socket. The native operator API remains
private to root. Both service units use bounded restart on failure.

## Set or revoke a grant

A missing policy allows inventory and cleanup. To admit just the
[offline demonstration](demo.json), use an atomic replacement in the
root-only policy directory. Execute the following in a root shell.

```sh
set -eu
cd /etc/skifflet-v0320
tmp=$(mktemp .execution.XXXXXXXX)
install -m0400 demo.json "$tmp"
mv -T "$tmp" execution.json
cd /opt/skifflet-v0320
./client run --name demo alpine:3.22 id
./client rm demo
```

The expected result is `uid=65532 gid=65532`. Removing the stopped
container frees its slot. A maximum of two standalone objects may be
present. To lock admission, remove only the active file as root.

```sh
unlink /etc/skifflet-v0320/execution.json
```

The engine opens the file for each admission. A change takes effect on
the next check, including start after create and automatic recovery.
Already running work continues. Use explicit stop and removal to retire
it. A missing grant can leave a replacement pending until authority
returns. A changed grant that rejects the requested configuration can
block recovery. Inspect the state before restoring access.

## Policy format

* The directory must be owned by root with mode 0700. The file must be
  a regular root-owned file with mode 0400, a single link and at most
  16384 bytes. Symlinks, malformed JSON, unknown fields, unsupported
  versions and invalid rules deny new work.
* Version 1 accepts at most 32 rules. An empty list denies all. Each
  rule matches the canonical image reference, exact manifest digest,
  literal argument vector and entire resources object together.
  Environment, volumes, ports and detachment are required. Init and
  restart default to false and `no`. Order matters in arrays.
* The [host profile](hub.json) bounds all rules. It permits no additional
  environment keys. The only mount is `boot-data` at `/data` and the
  only port is `127.0.0.1:18080:8080/tcp`. The demo grants neither.
  Restart policies require a detached job. Terminals, image pulls and
  the previous runtime activation marker are unavailable in this profile.
* Raw arguments and environment values can appear in the ledger. Keep
  sensitive material out of the policy. Approving a shell command also
  approves any interpretation of its input by that shell.

## Removal

Revoke grants and stop and retire jobs before disabling the adapter
and controller. Preserve the ledger and volume data. Inspect the
versioned unit files and state paths before removal. Follow the
[shutdown procedure](../v0310/README.md#decommission) for the matching
v0320 drain unit. Remove the dedicated context and policy directory
only after verifying their ownership and retention needs. Earlier
installations have separate paths and identities.
