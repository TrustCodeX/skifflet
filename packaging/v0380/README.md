# Offline Docker image management

**Linux 0.38.0-dev.1** · [ADR 0076](../../docs/adr/0076-offline-image-management.md)

This lab deployment grants one dedicated login access to a private Docker
context. It has an independent ledger, service account and offline image
store. It does not replace a system Docker socket or the default context.

## Install once

Use a dedicated Debian 13 amd64 guest with systemd, cgroup v2, denied
egress and Docker CLI 29.9.3. Reserve UID and GID 65516 for the adapter.
Use a login with a private primary group and no registry credentials.
Build the Linux workspace and static init as in the
[build guide](../v0310/README.md). Stage root-owned binaries and scripts
outside user-writable paths. Supply skifflet, skifflet-engine,
skifflet-docker, skifflet-init, skifflet-net, prepare.py and images.json.

The [fixture](seed.py) requires the locked [v0.37 profile](../v0370/README.md)
with exactly the three previously verified platform revisions. The source
must remain idle. It checks the source inventory before and after copying
the private image directories without reflinks. Aliases are independent.
Only the copy of Alpine 3.21 starts untagged. No ledger is copied.

```sh
sudo sh packaging/v0380/install.sh /path/to/input LOGIN
```

The installer refuses existing paths. Inspect a partial installation
before retrying. The services start locked and are not enabled at boot.
The controller has a private network namespace, permits only Unix sockets
and rejects acquisition. No firewall or DNS changes are needed.

## Read inventory as the selected login

Use a dedicated shell and exit it when done.

```sh
export DOCKER_CONFIG="$HOME/.docker-skifflet-v0380" DOCKER_CONTEXT=skifflet-v0380
docker version
docker images -a
docker image inspect alpine:3.22
```

The image ID is the config digest. The repository digest identifies the
selected platform manifest. Inspect includes layer diff IDs, tags, usage,
size and platform. It omits environment, host paths, history and runtime
defaults. Size and reclaimed bytes count compressed layer payloads.
They do not measure filesystem allocation. The client may hide untagged
rows unless asked for all images.

## Authorize maintenance

Only the operator can install or revoke a policy. A minimal policy for
management without command execution is

```json
{"version":5,"trusted_repositories":[],"manage_images":true,"rules":[]}
```

The [trial document](local.json) also allows bounded commands including
shells. Review it before granting that authority. Management covers the
entire dedicated store, independently of command rules. Trust every
process running as the selected login. Never enable it on a shared account.

```sh
admin=/opt/skifflet-v0380/skifflet
sudo "$admin" policy validate /etc/skifflet-v0380/local.json
sudo "$admin" policy apply /etc/skifflet-v0380/local.json
docker tag alpine:3.22 alpine:local
docker image inspect alpine:local
docker rmi alpine:local
sudo "$admin" policy revoke
sudo "$admin" policy show
```

Tagging is idempotent for the same manifest. Moving an existing alias,
cross-repository tagging, forced deletion, arbitrary filters and all-image
pruning are rejected. Removing a last name also retires unreferenced
content. A created or stopped container protects its manifest until the
container is removed. Review `docker images -a` before `docker image prune`.
Only untagged, unreferenced content qualifies. Pruning multiple images
can make partial progress on I/O failure. Inspect inventory before retrying.
After revocation the dedicated account can still list and inspect images.
