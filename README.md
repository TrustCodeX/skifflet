# Skifflet

Skifflet is an experimental Rust engine for Linux containers. A launcher
hands OCI workloads to systemd without leaving a resident shim per container.
The service catalog tracks instances and helps operators assess which callers
could lose access during maintenance. The name comes from *skiff*, a small, light boat.

## Run the private Rust gateway

[Skifflet Gateway 0.39.0-dev.1](gateway/README.md) is an optional, separate
process for one private synthetic HTTP route. It consumes native Compose
catalog reports over mutual TLS, probes each peer and balances eligible
replicas. The existing engine build stays unchanged.
[Service installation and recovery](gateway/systemd/README.md) · [Relay failover results](validation/gateway/persistent.md) · [Initial parallel trial](validation/gateway/README.md)

## Hosted sites

**Hosted sites are blocked for paid use.** See the [candidate and decision review](docs/qualification/hosted-sites.md) and [isolation proposal](docs/adr/0083-hosted-site-boundary.md).

## Discover local Compose services

On a compatible Linux controller with offline OCI Compose enabled, run
`skifflet catalog` to list services in authorized projects. Use
`skifflet catalog --project shop --json` to inspect a single project.
No Compose file is required. The snapshot reports observed bindings and
container health. Routing still requires an explicit interface mapping
and an independent reachability check.

[Catalog contract and validation](validation/catalog-native/README.md) · [ADR 0079](docs/adr/0079-native-compose-catalog.md)

## Manage local images with the original Docker CLI

**Linux 0.38.0-dev.1** · [Offline operator guide](packaging/v0380/README.md) · [Image lifecycle trial](validation/v0380/README.md)

List and inspect the dedicated local inventory without granting execution
or deletion rights. In the prepared test account, use a separate shell.

```sh
export DOCKER_CONFIG="$HOME/.docker-skifflet-v0380" DOCKER_CONTEXT=skifflet-v0380
docker images -a
docker image inspect alpine:3.22
```

With the operator's management grant, try `docker tag alpine:3.22 alpine:local`
and `docker rmi alpine:local`. The original tag stays intact. Review the
inventory before using `docker image prune`. Only untagged images with
no container references qualify. Created and stopped containers also
protect their images. The offline profile rejects downloads, tag replacement,
cross-repository aliases, forced image deletion and broad pruning.

## Refresh a trusted Docker Hub tag

**Linux 0.37.0-dev.1** · [Operator guide](packaging/v0370/README.md) · [Docker CLI trial](validation/v0370/README.md)

A dedicated account can now use the original Docker CLI to fetch tags
from operator-selected repositories. The host and execution policies
still bound which commands can run. In the prepared guest with the
operator grant and temporary importer window active, try

```sh
export DOCKER_CONFIG="$HOME/.docker-skifflet-v0370" DOCKER_CONTEXT=skifflet-v0370
docker pull alpine:3.22
docker run --pull=always --name version alpine:3.22 cat /etc/alpine-release
docker rm version
```

A normal run uses the cached tag first. Refresh selects a verified
manifest for future containers. Already created containers keep their
original revision. Trusting a publisher allows future code changes.
Use the pinned profile below when each revision needs prior approval.
These previews use separate installations and are locked by default.

## Run a reviewed image from an empty store

**Linux 0.36.0-dev.1** · [Operator guide](packaging/v0360/README.md) · [Cold and cached runs](validation/v0360/README.md)

The original Docker CLI can now fetch an approved missing image and run
it in a single command. In the prepared test account, with the operator
grant and downloader window active, try

```sh
export DOCKER_CONFIG="$HOME/.docker-skifflet-v0360" DOCKER_CONTEXT=skifflet-v0360
docker run --name calc --memory 32m --cpus 0.25 --pids-limit 12 alpine:3.22 sh -c 'echo $((17*19))'
docker rm calc
```

The result is `323`. The operator must approve the source, Linux amd64
manifest digest and execution limits before the first download. Jobs
stay offline. Cached jobs can run with no import permissions. Use
`--pull=never` to require local content. The explicit two-phase profile
below remains available for separate imports and review.

## Pull public images and run approved commands

**Linux 0.35.0-dev.1** · [Installation and phase transitions](packaging/v0350/README.md) · [Docker Hub trial](validation/v0350/README.md)

The original Docker CLI can now populate a fresh store from public Hub
repositories. A separate operator grant controls which images can run.
Both phases use the same private context. In the prepared guest, with
the import policy active and the temporary network window open, try

```sh
export DOCKER_CONFIG="$HOME/.docker-skifflet-v0350" DOCKER_CONTEXT=skifflet-v0350
docker pull alpine:3.22
docker pull busybox@sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a
```

After the operator closes the window, reviews the digests, switches to
offline mode and grants execution, the client can run local commands.

```sh
docker run --name calc --memory 32m --cpus 0.25 --pids-limit 12 alpine:3.22 sh -c 'echo $((17*19))'
docker rm calc
```

A missing image stays unavailable during execution. Only public
Linux amd64 images within the importer and runtime limits qualify.

## Run your own commands within an offline policy

**Linux 0.34.0-dev.1** · [Installation and rules](packaging/v0340/README.md) · [Docker CLI trial](validation/v0340/README.md)

An operator can now grant command execution in a verified local image
without enumerating each argument vector. Select a repository, pin a
manifest or allow the whole host-approved local inventory. A flexible
grant includes interpreters and shells. It keeps jobs offline with a
read-only root, no mounts and no published ports.

After the operator applies the [Alpine example](packaging/v0340/flexible.json),
try this in the dedicated test account on the Linux guest.

```sh
(
  export DOCKER_CONFIG="$HOME/.docker-skifflet-v0340" DOCKER_CONTEXT=skifflet-v0340
  docker run --name calc --memory 32m --cpus 0.25 --pids-limit 12 alpine:3.22 sh -c 'echo $((1250+3499+751))'
  docker inspect calc
  docker rm calc
)
```

The result is `5500`. The engine saves effective limits at creation and
checks them against current policy on each start. This preview starts
locked and uses a separate context. Exact grants remain available.

## Run approved applications directly from the terminal

**Linux 0.33.0-dev.1** · [Install and manage policy](packaging/v0330/README.md) · [Sales API and report](validation/v0330/README.md)

The original Docker CLI runs without sudo for a selected login on a
dedicated guest. The operator manages grants with the native CLI. With
the [demo rule](packaging/v0330/demo.json) enabled, try

```sh
docker context show
docker run --name demo alpine:3.22 id
docker ps -a
docker rm demo
```

The context is `skifflet`. The container prints `uid=65532 gid=65532`.
Use `sudo skifflet policy show` to inspect the active grant. The engine
checks the complete rule and local image digest before admission.
A fresh installation starts locked. The Docker API remains a subset.

The application trial used a separate policy to run a Python HTTP
service, recreate it against retained order data and generate an
independent read-only report in Alpine.

## Use an installed Docker endpoint

**Linux 0.32.0-dev.1** · [Install and configure](packaging/v0320/README.md) · [Guest results](validation/v0320/README.md)

The original Docker CLI can use an installed Skifflet adapter through a
private Unix socket. The controller checks an operator policy at create,
start and automatic replacement. A rule must match the image digest,
command and resources together. New installations deny execution until
the operator installs a policy.

With the offline demo enabled, run these commands in the guest.
The client launcher selects the dedicated `skifflet` context without
changing the default Docker context.

```sh
sudo /opt/skifflet-v0320/client run --name demo alpine:3.22 id
sudo /opt/skifflet-v0320/client ps -a
sudo /opt/skifflet-v0320/client rm demo
```

The command prints `uid=65532 gid=65532`. The demo admits no additional
arguments, shell, volumes or ports. This preview supports a subset of
the Docker API. It does not install a Docker daemon.

## Recover from controller and application failures

**Linux 0.31.0-dev.1** · [Install the systemd service](packaging/v0310/README.md) · [Read the guest results](validation/v0310/README.md)

The controller now starts at boot and systemd restarts it after a crash.
In the offline trial, the same HTTP container recovered from controller
loss, an application crash and a real guest reboot. Its manually stopped
peer stayed stopped. The shutdown hook saved service intent automatically.

The installed controller starts with execution locked. Each boot needs
an explicit image grant to run jobs. The test used a one-use grant and
a temporary Docker adapter. Recovery can interrupt traffic and still
requires confirmed shutdown evidence. Sudden power loss is untested.

## Recover a service after an orderly reboot

**Linux 0.30.0-dev.1** · [Docker CLI trial and setup](validation/v0300/README.md)

In the dedicated offline profile, `docker run -d --init --restart=on-failure:2`
retries a failing command twice. With `--restart=unless-stopped`, a service
can also return after an operator drains the guest and authorizes the new
boot. A manual stop survives the reboot. The trial recovered the same
HTTP container and volume while leaving its stopped peer alone.

The controller limits same-boot retries to two even for `unless-stopped`.
Recovery requires a fresh execution grant and a confirmed clean shutdown.
Power loss and unattended installation are outside this preview.

## Run long-lived services with the Docker CLI

**Linux 0.29.0-dev.1** · [Two HTTP endpoints, setup and results](validation/v0290/README.md)

In the offline service profile, `docker run -d` keeps a service alive
until it exits or an operator calls `docker stop`. The original Docker
CLI can pass multiple environment assignments, mount two named volumes
and publish two loopback TCP ports in a single request. The trial serves
writable data on one endpoint and read-only assets on the other.

The [walkthrough](validation/v0290/README.md#try-it) uses a dedicated
Unix socket, two reviewed images and an explicit service grant. The
foreground deadline remains 12 seconds. A command that ignores TERM
can still require forced shutdown. These capabilities are experimental
and are separate from the packaged alpha.

## Serve a file from a named volume with Docker run

**Linux 0.28.0-dev.1** · [Docker run trial and setup](validation/v0280/README.md)

In the dedicated offline profile, the original Docker CLI can pass a
message to BusyBox, mount a named volume and publish a loopback TCP port.
Run these commands inside the prepared guest. The HTTP server stays up
for seven seconds. The replacement Alpine container reads the file after
the server container is removed.

```sh
image=busybox@sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a
docker --context skifflet-jobs run -d --name web -v demo-data:/data \
  -e MESSAGE=skifflet -p 127.0.0.1:18080:8080/tcp "$image" sh -c \
  'printf "%s" "$MESSAGE" > /data/index.html || exit 2; timeout 7 httpd -f -p 8080 -h /data; test "$?" -eq 143'
curl --fail --retry 2 --retry-connrefused http://127.0.0.1:18080/index.html
docker --context skifflet-jobs wait web
docker --context skifflet-jobs rm web
docker --context skifflet-jobs run --name reader -v demo-data:/data:ro alpine:3.22 cat /data/index.html
docker --context skifflet-jobs rm reader
```

This example retains the file. Use only synthetic values and a fresh
trial volume. The grant covers one volume, one environment key and one
port mapping. It is separate from the terminal profile below. The
packaged alpha is unchanged.

## Open a Linux shell with the Docker CLI

**Linux 0.27.0-dev.1** · [Interactive trial, setup and limits](validation/v0270/README.md)

The original Docker CLI can start a foreground shell or open one inside
a running standalone job. Use a prepared Linux guest, the dedicated
terminal grant and the offline images described in the trial.

```sh
docker --context skifflet-jobs run -it --name shell alpine:3.22 sh
# Exit the foreground shell before continuing.
docker --context skifflet-jobs rm shell
docker --context skifflet-jobs run -d --name worker alpine:3.22 sleep 45
docker --context skifflet-jobs exec -it worker sh
# Exit the additional shell. The original sleep continues independently.
docker --context skifflet-jobs wait worker
docker --context skifflet-jobs rm worker
```

This opt-in profile supports one terminal per container, an explicit
`sh` command and a 60-second job lifetime. Exec shares the remaining
lifetime and the resource limits of its target. The default Docker
context and the packaged alpha are unchanged.

## Run custom commands with the Docker CLI

**Linux 0.26.0-dev.1** · [Trial, setup and limits](validation/v0260/README.md)

The [public job profile](docs/adr/0064-public-docker-jobs.md) accepts
official and namespaced Docker Hub repositories under operator policy.
After the [guest setup](validation/v0260/README.md#reproduce-in-a-disposable-guest),
use the original Docker CLI with the dedicated context. This leaves the
default context unchanged.

```sh
docker --context skifflet-jobs pull alpine:3.22
# The operator closes registry access and approves the local digest.
docker --context skifflet-jobs run --name identity alpine:3.22 id -u
docker --context skifflet-jobs rm identity
```

The command printed `65532`. The same build ran BusyBox by platform
digest. Each offline job accepts explicit arguments, runs for at most
12 seconds after startup and returns up to 4 KiB per stream after exit.
Use separate grants for project observation and lifecycle control.
Docker Compose plugin compatibility remains untested.

## Pull, create and run with the Docker CLI

**Linux 0.25.0-dev.1** · [Standalone trial and setup](validation/v0250/README.md)

On Debian 13.8 amd64, the original Docker CLI 29.9.3 pulled BusyBox
1.37.0-musl from Docker Hub through Skifflet and ran it without a Docker
daemon. A foreground job printed `skifflet` while a detached job ran.
The client also reported exit code 1 for `false`.

Follow the [isolated guest setup](validation/v0250/README.md#reproduce-on-a-fresh-isolated-guest)
first. The operator enables the pull and execution phases separately.

```sh
image=busybox@sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a
docker --context skifflet-jobs pull "$image"
# After the operator restores isolation and enables execution
docker --context skifflet-jobs create --name sample "$image" true
docker --context skifflet-jobs start sample
docker --context skifflet-jobs wait sample
docker --context skifflet-jobs rm sample
docker --context skifflet-jobs run "$image" echo skifflet
```

The [0.25 standalone endpoint](docs/adr/0063-docker-pull-create-run.md) accepts
one pinned image and five commands: `true`, `false`, `echo skifflet`, `id -u`
and `sleep 8`. It retains up to two single-use containers. Each runs offline
with a read-only root, one CPU, 64 MiB of memory and a limit of 32 tasks.
The trial excludes interactive shells, arbitrary images and the Docker Compose plugin.

## Docker CLI trials

Each trial uses an explicit context. The [packaged alpha](packaging/deb/NOTES.md)
has a separate, fixed workload profile.

| Linux preview | Context | Verified operations |
| --- | --- | --- |
| [0.36](validation/v0360/README.md) | `skifflet-v0360` | Automatically fetch a reviewed missing revision and retry creation |
| [0.35](validation/v0350/README.md) | `skifflet-v0350` | Import reviewed Hub images and execute commands under separate grants |
| [0.34](validation/v0340/README.md) | `skifflet-v0340` | Run arbitrary local commands and verify applied CPU, memory and task ceilings |
| [0.33](validation/v0330/README.md) | `skifflet` | Run Docker directly and administer policy with the native CLI |
| [0.32](validation/v0320/README.md) | `skifflet` | Use an installed adapter and persist exact execution rules across boots |
| [0.31](validation/v0310/README.md) | `skifflet-jobs` | Recover HTTP after controller and application failures and an automatic systemd drain |
| [0.30](validation/v0300/README.md) | `skifflet-jobs` | Forward TERM with `--init`, retry failed commands and recover services after an orderly reboot |
| [0.29](validation/v0290/README.md) | `skifflet-jobs` | Run, inspect, wait for and stop detached services with multiple volumes and ports |
| [0.28](validation/v0280/README.md) | `skifflet-jobs` | Pass environment values, retain a named volume and publish a loopback HTTP service |
| [0.27](validation/v0270/README.md) | `skifflet-jobs` | Start an interactive shell, enter a running job, resize and disconnect |
| [0.26](validation/v0260/README.md) | `skifflet-jobs` | Pull by tag or platform digest, run custom commands and capture stdout, stderr and exit status |
| [0.25](validation/v0250/README.md) | `skifflet-jobs` | Pull, create, start, wait, run, run detached, inspect and remove standalone containers |
| [0.24](validation/v0240/README.md) | `skifflet-control` | Stop, start, restart and remove individual project containers |
| [0.23](validation/v0230/README.md) | `skifflet` | Inspect containers, read logs and stats, list images, networks and volumes |
| [0.22](validation/v0220/README.md) | `skifflet` | List and filter containers in one project |

## Earlier Linux previews

**Linux 0.21.0-dev.1** · [Compare the same Compose shop on two engines](validation/v0210/README.md).
Both Linux guests retained an invoice across API replacement, a cache
restart and ordinary teardown. Guest port publication and anonymous
volume retention differed. Each engine used its own CLI for this comparison.

**Linux 0.20.0-dev.1** · [Plan and reconcile a four-service application](validation/v0200/README.md).
Upgrade one API behind Nginx while PostgreSQL, Redis and a second project
keep their identities. Inspect live bindings, restart a service or stop
and resume a project. This offline preview leaves the public alpha unchanged.

**Linux 0.19.0-dev.1** · [Keep a private writable root across retries](validation/v0190/README.md).

**Linux 0.18.0-dev.1** · [Isolate two network segments and publish multiple TCP ports](validation/v0180/README.md).

**Linux 0.17.0-dev.1** · [Run independent Compose projects under one controller](validation/v0170/README.md).

**Linux 0.16.0-dev.1** · [Authorize two independent applications with the same build](validation/v0160/README.md).
Review normalized Compose revisions, ordered service files, image users and executable probes.

**Linux 0.15.0-dev.1** · [Run a Rust billing API with PostgreSQL](validation/v0150/README.md).
Select public settings with `--env-file`, mount separate credentials for
two non-root users and wait for an executable readiness check. The
[guest trial](validation/v0150/RESULTS.md) verifies authentication, health
recovery and committed invoices across project recreation.

**Linux 0.14.0-dev.1** · [Run PostgreSQL with multiple Compose volumes](validation/v0140/README.md).
The [guest trial](validation/v0140/RESULTS.md) runs a database and a billing
client from one digest. It verifies read-only SQL input, persistent exports
and a private /work directory that survives retries and resets on recreation.

**Linux 0.13.0-dev.1** · [Run a stateful Compose application](validation/v0130/README.md).
The [guest trial](validation/v0130/RESULTS.md) stores invoices in SQLite,
gates the Node.js API on provider health and exercises bounded retries
with a fresh writable root. The published alpha package is unchanged.

**Linux 0.12.0-dev.1** · [Run Compose projects with OCI images](validation/v0120/README.md).
Two [guest examples](validation/v0120/RESULTS.md) exercise service DNS,
ordered startup, optional loopback TCP publication and recovery after
controller loss. The published alpha package is unchanged.

**Linux 0.11.0-dev.1** · [Connect application containers over private DNS](validation/v0110/README.md).
The [guest trial](validation/v0110/RESULTS.md) exercises a Node.js API backed by
Python and SQLite, loopback TCP publication, service replacement and controller
recovery. Ordinary runs stay offline. The published alpha package is unchanged.

**Linux 0.10.0-dev.1** · [Run application images with per-container settings](validation/v0100/README.md).
The [guest trial](validation/v0100/RESULTS.md) runs Node.js and Python with SQLite
concurrently, checks the original Node.js entrypoint and verifies CPU, memory
and task limits in the live cgroups. The published alpha package is unchanged.

**Linux 0.9.0-dev.1** · [Choose a public Docker Hub policy](validation/v090/README.md).
Pull previously unknown repositories and run custom commands. The
[guest trial](validation/v090/RESULTS.md) compares public and digest-only
policies with identical binaries. This is a Linux developer preview.

**Linux 0.8.0-dev.1** · [Pull reviewed Hub tags and open an Alpine shell](validation/v080/README.md).
Run `skifflet run -it alpine sh` offline after a verified pull. The
[guest trial](validation/v080/RESULTS.md) covers foreground exit codes,
terminal ownership and cleanup. The published alpha package is unchanged.

**Linux 0.7.0-dev.1** · [Run reviewed OCI images by digest](validation/v070/README.md).
The native engine derives arguments, environment and working directory from
image metadata. [Two guest trials](validation/v070/RESULTS.md) exercised
BusyBox, Alpine and an image built after the engine, with unchanged binaries.

**Linux 0.6.0-dev.1** · [Run Nginx and Redis with Compose](validation/v060/README.md).
Set the HTTP response and Redis memory limit, wait for a healthy dependency
and observe automatic retries with `skifflet compose ps`. The
[guest trial](validation/v060/RESULTS.md) covers the reviewed server
project in an isolated deployment. The published package is unchanged.

**Linux 0.5.0-dev.1** · [Run a two-service HTTP counter](validation/v050/README.md)
with `skifflet compose up`, `ps`, `logs` and `down`. The
[Linux trial](validation/v050/RESULTS.md) checks service identity,
volume persistence and recovery after controller loss. Execution is
limited to the reviewed counter project in a fresh deployment.

**Linux 0.4.0-dev.1** · [Run two isolated Alpine jobs](validation/v040/README.md)
with private DNS and optional HTTP publication on guest loopback.
The [network trial](validation/v040/RESULTS.md) checks collisions,
service replacement and controller loss. The preview uses a fresh ledger.

**Linux 0.3.0-dev.2** · [Run reviewed Alpine storage jobs](validation/v030/README.md)
with a persistent local volume, a disposable writable root or a read-only
synthetic bind. The [Linux trial](validation/v030/RESULTS.md) checks
what survives controller restart and what disappears after cleanup.
This preview requires fresh state. The published package is unchanged.

**Linux 0.2.0-dev.4** · The [previous workspace](validation/v020/README.md)
resolves three reviewed Docker Hub tags, applies OCI layers and runs jobs
offline. [Inspect](validation/v020/RESULTS-dev4.md) image layers and native
invocation history with `skifflet image inspect` and `skifflet ps -a`.
The [Linux trial](validation/v020/RESULTS-dev3.md) checks that
`skifflet rmi` protects images through container cleanup.
The [published alpha](packaging/deb/NOTES.md) retains its fixed workload profile.

**Compose preview** · [Compare six configurations](validation/compose/README.md)
with Docker Compose v5.7.0 using the standalone Linux CLI. Review resource
blockers and [volume consumers](validation/compose/README.md#review-storage-without-accessing-host-data)
with `compose plan` and trace declared startup dependencies with
`compose impact`. See the [combined validation](validation/compose/RESULTS.md).

**Stage 11** · [Live caller impact](experiments/stage11/results/README.md) · [Integrated service catalog](experiments/stage10/results/README.md) · [Local Rust engine and CLI](experiments/stage9/results/README.md) · [Startup cancellation and deadlines](experiments/stage8/results/README.md) · [Impact by caller](experiments/stage7/results/README.md) · [Local catalog](experiments/stage6/results/README.md) · [Host cost comparison](experiments/stage5/results/README.md) · [Architecture decisions](docs/adr/README.md) · [Contributing](CONTRIBUTING.md) · [Apache-2.0](LICENSE)

In a [five-VM trial](experiments/stage11/README.md), draining one payment
replica blocked checkout D while A could still place orders. When A's
route to the other replica went through the drained host, A also lost
service. Eight definite forecasts matched real requests. The catalog
withheld four answers because evidence had expired or a replica had
been replaced.

The [catalog CLI](experiments/stage10/README.md) lists services, instances,
dependencies and consumers from local engine observations and declarations.
Compare the same caller before and after a hypothetical gateway failure
using synthetic evidence. These commands run offline with Python 3.11+.

```sh
python3 -IB experiments/stage10/reader.py impact drain B --scenario baseline --caller A
python3 -IB experiments/stage10/reader.py impact drain B --scenario gateway --caller A
```

The [integrated Linux experiment](experiments/stage9/README.md) now runs
two replicas through one local Rust controller and CLI. It recovers both
identities after controller loss, replaces one replica and retains job
results across a guest reboot. The profile accepts only reviewed fixtures.

The [Linux process trial](experiments/stage0/results/README.md) recovered
short-job exits after systemd collected the transient services. The
[OCI trial](experiments/stage1/results/README.md) repeats the handoff
with Youki's `libcontainer`. A stop racing application startup exposed
a gap between supervisor readiness and the application's signal handler.
The [startup trial](experiments/stage8/README.md) separates the decision
to send start from a final check before exec. A systemd timer can then
bound the wait even after the launcher dies.

The [controller recovery trial](experiments/stage2/results/README.md) follows
one running OCI workload through a clean controller stop and a forced kill.
It checks the process identity, durable Instance binding and numbered output
on both streams. The [host cost trial](experiments/stage5/results/README.md)
compares Skifflet and Docker Engine across five paired rounds with up to
100 sleeping containers. The [developer alpha package](packaging/deb/README.md)
targets disposable Debian 13 and Ubuntu 26.04 amd64 guests. Review the
[qualification results and timing limitations](packaging/deb/RESULTS.md)
before using it. See the [release notes](packaging/deb/NOTES.md) and
[beta APT instructions](packaging/deb/BETA.md).

The [local catalog trial](experiments/stage6/results/README.md) followed
two replicas through replacement on one guest. [Replay the inventory](experiments/stage6/README.md#try-the-recorded-inventory)
to see which Instance survived. The [project site](https://skifflet.com/)
shows measured host costs and simulated multi-host scenarios.

Try the [multi-host replay](experiments/stage7/README.md) from the repository
root with Python 3.11 or later. Draining B leaves checkout A with a path to
payments, blocks D and leaves E uncertain. Change the route through B to see
how a shared gateway can also remove A's alternative.

```sh
python3 -I -B experiments/stage7/replay.py
python3 -I -B experiments/stage7/replay.py --case gateway --caller A
```

On Apple silicon, the [local macOS experiment](experiments/macos/README.md)
boots a disposable ARM64 Linux guest. After a local build, open an
[interactive Alpine shell](experiments/macos/README.md#interactive-alpine-shell),
run a [command or pipeline](experiments/macos/results/commands.md) or try
[hello-world](experiments/macos/results/hello-world.md).

```sh
./experiments/macos/target/skifflet run -it alpine sh
./experiments/macos/target/skifflet run alpine cat /etc/os-release
./experiments/macos/target/skifflet run busybox sh -c 'echo hello | tr a-z A-Z'
```

For a separate [curl installation trial](experiments/macos/README.md#install-curl-in-a-disposable-shell),
use `run --network=alpine -it alpine sh` and run `apk add curl` inside
the guest. This mode opts into a disposable root shell and restricted
package downloads. The default shell stays offline and unprivileged.

The [offline smoke test](experiments/macos/results/README.md) still runs
three fixed workloads. These trials are separate from the amd64 evaluation.

## Control a container with the original Docker CLI

**Linux 0.24.0-dev.1** · [Lifecycle trial and setup](validation/v0240/README.md)

The Linux preview has an optional control endpoint for one approved
offline project revision. With the dedicated control account and context
configured, these commands affect one member at a time.

```sh
docker --context skifflet-control stop inventory-cache-1
docker --context skifflet-control start inventory-cache-1
docker --context skifflet-control restart inventory-cache-1
docker --context skifflet-control stop inventory-cache-1
docker --context skifflet-control rm inventory-cache-1
```

Only stopped containers can be removed. Named volumes remain. The reader
below has a separate identity and cannot issue these commands. Use the
native CLI to create the project. This trial does not cover the original
Compose plugin or a general Docker daemon replacement.

## Observe services with the original Docker CLI

**Linux 0.23.0-dev.1** · [Docker API observations](validation/v0230/README.md).

With the optional adapter and dedicated reader context configured, inspect
one operator-selected project from the unmodified Docker CLI 29.9.3.

```sh
docker --context skifflet ps
docker --context skifflet inspect inventory-cache-1
docker --context skifflet images --digests
docker --context skifflet logs --tail 1 inventory-cache-1
docker --context skifflet stats --no-stream
docker --context skifflet network ls
docker --context skifflet volume ls
```

Images are limited to project references. Logs contain approved fixture
messages only. The CLI may display zero for unavailable block I/O.
Use the native CLI to change state. This developer preview targets a
dedicated Linux guest with no Docker daemon.

### Earlier container listing trial

**Linux 0.22.0-dev.1** · [Read-only Docker API trial](validation/v0220/README.md).

With the optional adapter running and the dedicated lab context configured,
use `docker --context skifflet ps` or `docker --context skifflet ps -a`.
Two runs verified active and stopped containers, filters and stable
identities for one project. The native CLI still controls all changes.
The original Compose plugin remains untested against this endpoint.

## One service across several hosts

Suppose checkout needs the payments **Service** to place an order. It
declares a **Dependency** on the provider's `charge` **Interface**.
Two **Instances** of payments serve that contract on different hosts.
Draining one host changes the available replicas while the contract stays
the same.

The [live service catalog proposal](docs/adr/0008-live-service-catalog.md)
combines declarations, host reports and observed calls. The engine would
use the same identities on a single offline host. Sharing that information
across hosts remains optional.

Can every checkout replica reach the remaining payment provider? In the
[impact analysis example](docs/adr/0009-consumer-reachability-and-impact.md#worked-example),
one caller keeps a working path, another loses its only path and a third
has stale evidence. The catalog would explain the risk for each operation
without changing how requests are routed.

## The proposed startup path

```mermaid
flowchart TD
    E[Skifflet controller] -->|Requests a unit| S[systemd]
    S -->|Starts| L[Temporary Rust launcher]
    L -->|Creates via libcontainer| W[OCI workload]
    S -.->|Supervises after handoff| W
    W -->|stdout and stderr| J[journald]
```

In the experiment the launcher uses Youki's `libcontainer` and exits after
handing supervision to systemd and releasing the workload. The controller
can go offline without closing an output pipe or terminating a child
process that the workload needs.

## Recovering an exit after the unit disappears

In [stage 3](experiments/stage3/results/README.md) the controller loses
its reply to a start request. A short job runs to completion while the
controller is down and SQLite is locked. A systemd exit hook writes the
manager result to an independent file.

The driver waits for the transient unit to disappear, interrupts result
import and cleanup, then retries. The test requires one durable result
per Instance, the same receipt on replay and no duplicate launch. Missing
evidence must leave the outcome unknown. Conflicting results must block
further recovery and preserve the original exit.

Read [the supervision proposal](docs/adr/0004-supervision.md), follow
[the recovery path](docs/adr/0005-recovery.md), then review
[the failure tests and measurement plan](docs/adr/0007-evaluation.md).

## What happens when a service runs out of resources?

In [stage 4](experiments/stage4/results/README.md), one OCI workload
exhausted its 32-task budget and ignored SIGTERM. Another hit its 64 MiB
memory limit. In both cases systemd reported a kill. The exit hook ran
outside the exhausted workload and recorded the counters needed to tell
the two cases apart. In each of the five rounds a neighboring service
kept writing consecutive messages to both streams.

After a guest reboot, the driver preserved the exit of a service that
stopped during shutdown. An attempt interrupted before submission had
no exit to report. Neither attempt triggered a replacement.

## Scope

The [evaluation plan](docs/adr/0007-evaluation.md) starts on one
[disposable Linux VM](docs/adr/0010-host-compatibility.md). Stage 0 checks the
[supervision handoff](docs/adr/0011-process-ownership-and-lifecycle.md)
with a controlled Linux process. Stage 1 uses a prepared OCI bundle.
Stage 2 introduces a local Rust controller and SQLite state for one replica.
Stage 3 follows short jobs through exit, result import and cleanup.
Stage 4 tests isolation, resource exhaustion and guest reboot.
[Stage 5](experiments/stage5/README.md) measures the whole guest, including
the experimental Python controller and the Rust launcher. Its results
apply to one single-vCPU setup.
[Stage 6](experiments/stage6/README.md) checks a read-only local inventory
against reconciled execution records with and without a reader.
[Stage 7](experiments/stage7/results/README.md) evaluates synthetic reports
for seven hosts at a fixed time.
[Stage 11](experiments/stage11/results/README.md) tests caller impact with
authenticated traffic between dedicated fixture services on isolated VMs.
Later Linux previews add scoped Docker Hub pulls and private project networks.
The Docker CLI trials do not cover image builds or general orchestration.
The [decision index](docs/adr/README.md) separates project policy from open
technical questions.

## License

Skifflet is open source under the [Apache License 2.0](LICENSE).
