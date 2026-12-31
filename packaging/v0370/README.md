# Docker Hub tag refresh by repository

**Linux 0.37.0-dev.1** · [ADR 0075](../../docs/adr/0075-trusted-repository-tags.md)

Use this profile only when the operator trusts the repository publisher
to choose future code. For prior approval of each revision use the
[version 4 deployment](../v0360/README.md) from its corresponding revision.
Keep stores, binaries, system units and account contexts separate.

## First installation

Prepare an isolated Debian 13 amd64 guest with systemd, cgroup v2, a
deny-egress firewall and a dedicated login with a private primary group.
Reserve UID and GID 65517 for the adapter and 65531 for the downloader.
Use the original Docker CLI 29.9.3 on PATH. Keep the login configuration
free of registry credentials. Build the current revision using the
[Linux build guide](../v0310/README.md#first-install), including the matching
skifflet-docker adapter, static init, prepare.py and images.json.

Stage root-owned inputs and scripts without untrusted writers. Resolve
auth.docker.io, registry-1.docker.io and production.cloudfront.docker.com
on a separate trusted machine. Supply only reviewed public IPv4 addresses
and these names in a private hosts file, one address and name per line.
The service mounts its own copy. Leave guest DNS and outbound access
blocked. The installer refuses existing paths and verifies the Docker
client checksum. Inspect a partial installation before retrying.

```sh
sudo sh packaging/v0370/install.sh /path/to/input /path/to/hosts LOGIN
```

The two services start locked and are not enabled at boot. Neither the
installer nor the engine configures the firewall. Run the next commands
from a dedicated shell as the selected login. Leave that shell when done.

```sh
export DOCKER_CONFIG="$HOME/.docker-skifflet-v0370" DOCKER_CONTEXT=skifflet-v0370
admin=/opt/skifflet-v0370/skifflet
docker version --format '{{.Client.Version}} {{.Server.Version}}'
sudo "$admin" policy show
sudo "$admin" policy validate /etc/skifflet-v0370/automatic.json
```

## Review authority before enabling the account

The [host ceiling](hub.json) enables dynamic tags for two official
repositories. The [sample policy](automatic.json) grants that account
permission to fetch any tag in either repository and execute arbitrary
commands, including shells. Treat every process under that login as
authorized. Never apply the sample to a shared login.

* Version 5 requires up to eight distinct canonical repository names in
  `trusted_repositories`. An empty list disables acquisition. No wildcards,
  digests, alternate registries or credentials belong in that list.
* Supply 1–32 complete [execution rules](../v0340/README.md#what-the-grant-means).
  Each must select a trusted repository or a verified local revision.
  A rule can constrain execution to one digest while allowing other
  revisions to download. Pull explicitly before a digest-constrained
  first run. Trust alone cannot authorize execution.
* The sample caps commands at eight arguments and 256 serialized bytes.
  Limits default to 500 milli-CPUs, 48 MiB and 16 tasks. Requests may
  lower those values. Each job uses UID 65532 and a read-only root
  without network, ports, volumes or host credentials.

Only the operator should enable HTTPS for the importer, using the
reviewed destinations, an external expiry and a verified rollback.
Apply the policy after checking the profile and opening the bounded
window. Use the original Docker CLI without sudo.

```sh
sudo "$admin" policy apply /etc/skifflet-v0370/automatic.json
docker pull alpine:3.22
docker run --pull=always --name version alpine:3.22 cat /etc/alpine-release
docker rm version
sudo "$admin" images --json
sudo "$admin" policy revoke
sudo "$admin" policy show
```

Close the window immediately and verify firewall restoration independently.
Revocation does not close a firewall. It prevents new pulls, creates and
starts. To allow offline execution only, validate and apply a copy with
an empty trust list and rules for locally available content.

## Refresh semantics

A normal run uses a cached tag first. A miss allows the CLI to pull.
Use `--pull=never` to require local content. An explicit pull and
`--pull=always` each perform a real download even on a hit. A denied
refresh cannot fall back to a stale run. Only one import can run at once.

The private tag index holds up to 32 bindings. Native inventory exposes
all aliases in `tags` and the first alias or null in `tag`. Content
is keyed by Linux amd64 manifest digest. Same-repository aliases reuse
verified content. Existing containers retain the manifest selected at
create. There is no scheduled update, automatic redeployment or pruning.
The store retains up to eight immutable revisions. Plan a fresh isolated
installation at capacity. Never hand-edit the index or delete image
directories in a live deployment.
