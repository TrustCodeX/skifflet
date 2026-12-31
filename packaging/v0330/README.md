# Direct Docker access on a dedicated Linux guest

Install the original Docker CLI and the Skifflet CLI on the guest PATH.
The named login can submit approved jobs to the adapter. The controller
accepts administration only through the private root socket.

## Prerequisites

Use a fresh Debian 13 amd64 lab guest with systemd, cgroup v2, util-linux,
Python 3, nftables, file and the reviewed offline firewall. Reserve UID and
GID 65521 for the adapter. Use an existing dedicated login with a private
primary group and numeric UID and GID between 1000 and 59999. All processes
running as that user share the grant. No Docker daemon is needed.

Build this workspace using the [Linux build procedure](../v0310/README.md#first-install).
Include the matching Linux `skifflet-docker` adapter, static musl
`skifflet-init` and the original Docker CLI 29.9.3 binary named `docker`
in the reviewed root-owned binary directory. The installer checks the
original client against SHA-256
`be24a4c6ba82b1db4f53bc34adc778bbeae12ab3b5bdaeab7d15846c0e5976bc`.

Stage private copies of only the verified Skifflet offline directories
named `oci-<manifest hex>` in a separate root-owned image directory.
Each includes its original index, blobs and normalized root. Do not copy
other deployment state.

| Canonical reference | Manifest SHA-256 | Normalized root SHA-256 |
| --- | --- | --- |
| `library/alpine:3.22` | `9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63` | `2a4876befba62eae14726d61e5bda49099e8325c4a4fbf6c98af215be08fc060` |
| `library/python@sha256:8f4d8ec8d5b2dfa4e337d6d8daf296a1f71203635ba2a1986873e3f617ec8391` | `8f4d8ec8d5b2dfa4e337d6d8daf296a1f71203635ba2a1986873e3f617ec8391` | `ae2c212ba025d89b6b8359e79f940286d56f6c3d325c94c17bad9f16a1f5cab0` |

## Install once

Check the target login has no Docker environment overrides, command
aliases, pre-existing Docker configuration or other work in progress.
Review the staged installer and input directories before using sudo.
Run this from the repository as the selected login.

```sh
sudo sh packaging/v0330/install.sh /path/to/bin /path/to/images "$(id -un)"
docker context show
docker version
docker ps -a
sudo skifflet images --json
sudo skifflet policy show
```

The installer refuses existing binaries on its PATH, matching links in
`/usr/local/bin`, existing deployment paths, a Docker daemon socket and
an existing `~/.docker` directory. It creates two new links, renders units
for the chosen numeric identity and selects `skifflet` inside the new
client configuration. The adapter needs its own UID and the terminal
user's primary group to expose the private Docker socket. Only the
selected UID passes the socket credential check. The adapter drops all
capabilities before executing Rust code. Its supplementary group can
reach the separate jobs socket. No sudoers rule is installed.

## Manage admission

The installation starts locked. Inspect the exact candidate first.
Apply only a reviewed file. Either command also accepts `-` for stdin.

```sh
sudo skifflet policy validate /etc/skifflet-v0330/demo.json
sudo skifflet policy apply /etc/skifflet-v0330/demo.json
docker run --name demo alpine:3.22 id
docker ps -a
docker rm demo
sudo skifflet policy show --json
sudo skifflet policy revoke
```

The [demo](demo.json) grants one literal foreground command with no
mounts, ports, environment overrides or restart. Expect `uid=65532 gid=65532`.
At most two objects may exist. Remove stopped containers to release slots.

The [policy format](../v0320/README.md#policy-format) still applies with
the [new host profile](hub.json). The only volume target is `sales-data`
at `/data`. The only permitted publication is loopback TCP 18080 to 8080.
The controller checks every rule against local manifest identity. It
rejects an invalid candidate before updating the active file. Validation
does not reserve resources or guarantee application startup.

Show returns the policy, rule count and SHA-256 of the exact stored bytes.
Apply stages a mode 0400 file in `/etc/skifflet-v0330`, syncs it, atomically
replaces `execution.json` and syncs its directory. Revoke removes the
policy and syncs the directory. After an uncertain reply, check state
before retrying. Revocation blocks new starts and automatic replacements.
Use explicit stop for running services. Inspection and removal remain
available. Never store secrets in a policy.

## Removal

Revoke access, retire containers and inspect remaining volumes before
stopping the adapter and controller. Record the selected context and
verify the two symlink targets before unlinking only the installed links.
Use the original client to change context and remove the trial context
first. Preserve unrelated client settings and all retained state. Follow
the [previous drain procedure](../v0310/README.md#decommission) with
v0330 paths. If installation stops midway, inspect the units, symlinks
and directories before discarding any incomplete deployment.
