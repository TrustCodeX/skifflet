# Automatic pulls for reviewed Docker runs

**Linux 0.36.0-dev.1** · [ADR 0074](../../docs/adr/0074-automatic-pull-on-miss.md)

Use this opt-in preview when the operator can review a Linux amd64
platform manifest before download. Use the [two-phase workflow](../v0350/README.md)
for discovery and explicit pulls. A dedicated controller now handles an
authorized miss and a subsequent cached create in one Docker context.

## First installation

Prepare an isolated Debian 13 amd64 guest with systemd, cgroup v2, a
deny-egress firewall and a dedicated login with a private primary group.
Reserve UID and GID 65518 for the adapter and 65531 for the downloader.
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
sudo sh packaging/v0360/install.sh /path/to/input /path/to/hosts LOGIN
```

The two services start locked and are not enabled at boot. Neither the
installer nor the engine configures the firewall. Run the next commands
from a dedicated shell as the selected login. Leave that shell when done.

```sh
export DOCKER_CONFIG="$HOME/.docker-skifflet-v0360" DOCKER_CONTEXT=skifflet-v0360
admin=/opt/skifflet-v0360/skifflet
docker version --format '{{.Client.Version}} {{.Server.Version}}'
sudo "$admin" policy show
sudo "$admin" policy validate /etc/skifflet-v0360/automatic.json
```

## Review both grants

The [example](automatic.json) is a version 4 document. This profile
accepts only version 4. The operator replaces the whole document atomically.

* The host [repository ceiling](hub.json) applies to all requests.
  Narrow it before installation when needed.
* The mandatory `imports` array contains up to eight unique canonical
  sources and unique platform digests. A tag must still resolve to its
  approved revision. A digest reference must agree with its pin. One
  identity has one source. Use an empty array for cached jobs only.
* The mandatory `rules` array contains 1–32 [flexible execution rules](../v0340/README.md#what-the-grant-means).
  Each must select an approved source or verified local image. Every
  runnable request must fit a single complete rule. An execution wildcard
  cannot expand the download list. An import entry alone grants no
  command authority. Arbitrary commands include shells and interpreters.
* An approved create miss returns HTTP 404. The original CLI chooses
  whether to pull. The controller correlates the next pull for up to ten
  seconds with the source, peer process and active policy. It tracks one
  miss at a time. Another miss can supersede a pending one. An independent
  pull, including a forced refresh, is outside this workflow. The selected
  login can reproduce the protocol, so treat all its processes as trusted
  within the grant.
* An accepted pull gets a bounded worker ticket. Replacing or revoking
  the policy clears the handoff. An in-flight transfer can finish reading
  data but cannot publish through an invalidated ticket. Revoking a grant
  does not evict cached content or stop an already running workload.
  The client must retry create. The controller rechecks actual content
  and execution permissions on create and start.

## First run

Independently verify the current platform manifests against the two pins.
For a cold run arrange an external, automatically expiring HTTPS exception
for UID 65531 only, limited to the reviewed addresses, TCP 443 and
established replies. Never delegate this exception to the login or the
workloads. Provide independent cleanup on error. In the lab the hard
limit is 120 seconds. Jobs have read-only roots, UID and GID 65532,
no mounts, no published ports and no egress throughout.

Inside the controlled window, with a locked starting policy, run

```sh
(
  set -eu
  trap 'sudo "$admin" policy revoke' EXIT
  sudo "$admin" policy apply /etc/skifflet-v0360/automatic.json
  docker run --name calc --cpus 0.25 --memory 32m --pids-limit 12 alpine:3.22 sh -c 'echo $((17*19))'
  docker rm calc
  docker run --name literal busybox@sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a printf '%s|%s' 'hello world' '$HOME'
  docker rm literal
)
```

Close the exception immediately on success or failure. Confirm the
original ruleset, absence of downloader processes, locked policy and
empty job list. Inspect retained content with the native CLI.

```sh
sudo "$admin" images --json
sudo "$admin" policy show
docker ps -a
```

## Cached run without registry access

After both images have been verified, the operator can remove all import
authority while retaining execution rules. Keep the firewall closed.

```sh
(
  set -eu
  trap 'sudo "$admin" policy revoke' EXIT
  sudo cat /etc/skifflet-v0360/automatic.json |
    python3 -I -c 'import json,sys; p=json.load(sys.stdin); print(json.dumps(dict(p,imports=[])))' |
    sudo "$admin" policy apply -
  docker run --name cache --pull=never alpine:3.22 id
  docker rm cache
)
```

After confirming cleanup, stop the profile if it is no longer needed.

```sh
sudo systemctl stop skifflet-v0360-docker skifflet-v0360
```
