# Import and run public Docker Hub images

**Linux 0.35.0-dev.1** · [ADR 0073](../../docs/adr/0073-policy-controlled-hub-import.md)

The selected login keeps one Docker context. An operator switches between
two conflicting systemd units. The import controller cannot start jobs.
The offline controller cannot download missing images. Each unit uses the
same private state, image inventory and controller lock. The adapter runs
as a third identity distinct from both the user and importer.

## First installation

Use an isolated Debian 13 amd64 guest, cgroup v2, systemd and an existing
deny-egress firewall. Reserve UID and GID 65519 for the adapter and 65531
for the importer. Select a dedicated login with a private primary group.
Every process of that login has the same Docker authority. Install the
original Docker CLI 29.9.3 on PATH. The installer verifies its checksum.

Follow the [Linux build procedure](../v0310/README.md#first-install)
for this revision. Include the matching skifflet-docker binary. Use
root-owned staging directories and inputs with no untrusted writers.
On a separate trusted machine resolve only these public IPv4 endpoints
and verify their destinations before each trial.

* auth.docker.io
* registry-1.docker.io
* production.cloudfront.docker.com

Supply a root-owned hosts file with one reviewed address and name per
line. The import unit mounts this file privately over /etc/hosts. It
does not modify system name resolution. Keep DNS and outbound traffic
blocked. The installer never modifies firewall rules. It refuses an
existing deployment or client configuration. Review partial installations
manually. It starts the locked import controller and adapter without
enabling boot startup.

```sh
sudo sh packaging/v0350/install.sh /path/to/input /path/to/hosts LOGIN
```

Run the following in a dedicated shell as the selected user. Keep the
configuration free of registry credentials. Close the shell when done.

```sh
export DOCKER_CONFIG="$HOME/.docker-skifflet-v0350" DOCKER_CONTEXT=skifflet-v0350
admin=/opt/skifflet-v0350/skifflet
docker version --format '{{.Client.Version}} {{.Server.Version}}'
sudo "$admin" policy show
sudo "$admin" images --json
```

## Import phase

The [host profile](hub.json) permits arbitrary public Hub repositories.
Narrow it before installation if required. The [import example](imports.json)
allows tags for Alpine and one platform digest for BusyBox. No rule grants
execution. Changing a repository does not require a rebuild.

Version 3 accepts 1–32 rules. Each requires a canonical repository such
as `team/tool` or the explicit wildcard `*`, plus boolean `allow_tags`.
With tags disabled, only platform digest requests qualify. Add `digest`
to require one exact sha256 manifest. A pin cannot be combined with tag
permission. The host's digest requirement always wins. Use wildcards
only when the caller is trusted to select the content to import.

Validate before opening a short, externally enforced egress window. Use
only importer UID 65531, the reviewed destination addresses and TCP 443,
with only established replies. Set automatic expiry within 120 seconds
and arrange independent cleanup on failure. The operator is responsible
for verifying the firewall. Do not rely on the policy file to enforce it.

```sh
sudo "$admin" policy validate /etc/skifflet-v0350/imports.json
```

Inside the window, apply the grant, pull and revoke it even on failure.

```sh
(
  set -eu
  trap 'sudo "$admin" policy revoke' EXIT
  sudo "$admin" policy apply /etc/skifflet-v0350/imports.json
  docker pull alpine:3.22
  docker pull busybox@sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a
)
```

Revoke the firewall exception immediately. Verify the original rules,
no remaining worker under UID 65531, no jobs and a locked policy. A
revocation denies further requests and prevents publication while the
grant is absent. It does not cancel network reads already in flight.
Inspect the local inventory and compare the selected Linux amd64 digests
with an independent review before switching. A changed tag requires
review. Do not silently update the pins in [jobs.json](jobs.json).

## Offline phase

```sh
sudo "$admin" images --json
sudo systemctl stop skifflet-v0350-docker skifflet-v0350-import
sudo systemctl start skifflet-v0350 skifflet-v0350-docker
sudo "$admin" policy show
```

The import grant lives in the controller runtime directory. Execution
grants live under /etc/skifflet-v0350. The import controller refuses
existing jobs, outstanding work or an execution grant. Both versions 1
and 2 retain their [offline semantics](../v0340/README.md#what-the-grant-means).
Only use the following example with reviewed images and a trusted client.
It allows arbitrary code including interpreters in the two pinned images.

```sh
(
  set -eu
  trap 'sudo "$admin" policy revoke' EXIT
  sudo "$admin" policy apply /etc/skifflet-v0350/jobs.json
  docker run --name calc --cpus 0.25 --memory 32m --pids-limit 12 alpine:3.22 sh -c 'echo $((17*19))'
  docker inspect calc
  docker rm calc
)
```

Use the same source reference that was imported. The preview binds one
source per revision and supports up to eight immutable local identities.
It rejects unsupported image layouts. There is no credential passthrough,
private registry, privileged execution or automatic pull on an offline miss.

Before returning to import, revoke execution, remove all trial jobs, check
that the guest is idle and stop both the adapter and offline controller.
Refresh the reviewed hosts file if necessary. Start the import controller
and adapter with egress closed. Never enable both controllers at boot.
