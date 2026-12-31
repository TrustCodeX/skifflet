# Offline Docker policy preview for Linux amd64

This side-by-side trial uses the original Docker CLI 29.9.3 and an existing
dedicated login with a private primary group. Keep the default context,
PATH and earlier installations intact. Use a dedicated Debian 13 guest
with systemd, cgroup v2, a deny-egress firewall and unused UID/GID 65520.
The adapter runs as 65520. All processes of the selected login share its
Docker permissions. Only root can manage policy through the native API.

## First installation

Build this revision as in the [Linux build guide](../v0310/README.md).
Include the matching `skifflet-docker` adapter. Use a root-owned original
Docker client on PATH and the two [verified local images](../v0330/README.md#prerequisites)
from the previous trial. Stage only the two image directories, never the
previous ledger or its grants. All staging paths and scripts must be
root-owned and inaccessible for writes from other users.

Run the installer as root with absolute input paths and the selected
login. It refuses collisions and verifies the client checksum. Services
start locked and are not enabled at boot. Inspect any partial installation
before retrying. There is no in-place upgrade.

```sh
sudo sh packaging/v0340/install.sh /path/to/input /path/to/images LOGIN
```

As that login, enter a subshell for this experiment. Confirm both versions
and the private endpoint before delegating any commands. Have an operator
review the candidate file and its inventory first.

```sh
(
  set -eu
  export DOCKER_CONFIG="$HOME/.docker-skifflet-v0340" DOCKER_CONTEXT=skifflet-v0340
  docker version --format '{{.Client.Version}} {{.Server.Version}}'
  docker context inspect --format '{{.Endpoints.docker.Host}}' skifflet-v0340
  admin=/opt/skifflet-v0340/skifflet
  sudo "$admin" policy show
  sudo "$admin" policy validate packaging/v0340/flexible.json
  trap 'sudo "$admin" policy revoke' EXIT
  sudo "$admin" policy apply packaging/v0340/flexible.json
  docker run --name example --cpus 0.25 --memory 32m --pids-limit 12 alpine:3.22 sh -c 'echo hello'
  docker inspect example
  docker rm example
)
```

## What the grant means

[flexible.json](flexible.json) authorizes **arbitrary code**, including
shells and interpreters, in every admitted Alpine revision. Keep the grant
short-lived. Use [demo.json](demo.json) for the narrower version 1 identity
check. A policy update replaces the entire document.

* Version 2 takes 1–32 complete rules. A rule must match at least one
  verified local image. Use a canonical repository such as `library/python`
  or `*` for any repository allowed by [the host](hub.json). Add a
  `digest` field with the full SHA-256 manifest reference to pin content.
  Omission trusts future local revisions. Wildcards cannot enable a pull.
* Set `command` to `any`. Count the executable in `max_args` (1–32).
  `max_argv_bytes` (5–1024) bounds compact UTF-8 JSON including brackets,
  quotes and escaping. Each argument must be at most 256 bytes without
  control characters. The program name cannot be empty or start with
  two hyphens. Supply a command explicitly.
* Set `cpu_millis` to 10–1000, `memory_mib` to 16–64 and `pids` to 4–32.
  Docker accepts whole milli-CPUs, MiB and tasks. Zero on the Docker wire
  means omitted. The first rule satisfying the entire request fills in
  omitted values. An overlapping broader rule can grant more authority.
  No two rules combine. Later starts recheck the saved values unchanged.
* Flexible jobs run in the foreground as 65532:65532 with a read-only root.
  No TTY, environment overrides, mounts, published ports, external network,
  init or automatic restart. At most two retained jobs share this profile.

Revocation blocks new admissions, including start of a created job. It
does not stop live programs. Remove trial jobs by their known names before
stopping the profile. Check the private context for leftovers and confirm
the default context is unchanged outside the subshell.

```sh
sudo /opt/skifflet-v0340/skifflet policy revoke
sudo systemctl stop skifflet-v0340-docker.service skifflet-v0340.service
```
