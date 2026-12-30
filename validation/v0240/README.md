# Linux 0.24.0-dev.1 · Control one container with the Docker CLI

The original Docker CLI 29.9.3 on Linux amd64 used API 1.56 to stop,
start, restart and remove individual Skifflet containers. The
[reader](../v0230/README.md) remained read-only. There was no Docker
daemon, default Docker socket or change to a default context.
[ADR 0062](../../docs/adr/0062-docker-container-lifecycle.md) describes
the grant and the rejection criteria.

## Command matrix

The operator first creates the approved project through the native API.
Run the following as the dedicated control principal after lab setup.
Use the separate observation account for `docker --context skifflet ps -a`
and `docker --context skifflet inspect inventory-cache-1`.

```sh
docker --context skifflet-control stop inventory-cache-1
docker --context skifflet-control start inventory-cache-1
docker --context skifflet-control restart inventory-cache-1
docker --context skifflet-control stop inventory-cache-1
docker --context skifflet-control rm inventory-cache-1
```

| Request under /v1.56/containers/{target} | Verified behavior |
| --- | --- |
| POST /stop | Redis exited with code zero. The member remained visible in ps -a. Its sibling stayed healthy. |
| POST /start | The same container ID and creation time acquired a new invocation and process. Repeating start or stop in the requested state left the invocation unchanged. |
| POST /restart | A live or individually stopped member started a new invocation. The volume retained its native identity. |
| DELETE | Only an individually stopped member could be removed. The last removal closed the generation. The volume survived and was reused on the next native up. |

Targets can be exact names, full IDs or unique prefixes. A completed
mutation returns 204. Unchanged start and stop return 304. An unknown ID
returns 404. Running removal, ambiguous targets and conflicting state
return 409. A revision outside the grant returns 403. Options including
force, volume removal, alternate signals and custom timeouts are rejected.
No attachment, creation, build, exec, container update or Docker Compose
plugin qualification is implied.

The grant covers a running project with independently supervised members,
no inter-service dependencies, automatic restarts, published ports or
writable root layers. An individual stop leaves the project active even
if every member is stopped. A whole-project native stop uses a different
state and requires native resume. After an individual stop, resume the
member before whole-project updates. After removal, use native down and
up to rebuild the declared topology. An operator can always use native
down to retire a stable generation. Removal never edits the Compose file.

## How the boundary works

The controller opts in separately to observations and to one approved
project revision. Two isolated instances of the same adapter binary
enforce different UIDs using kernel peer credentials. Neither instance
can use the operator socket, database, journal or service manager.
The writer supports discovery and the four lifecycle routes only.
A principal with access to its scoped socket can also speak the bounded
native protocol directly. Authorization is enforced in the controller.

A single input worker checks credentials and reads a frame of at most
512 bytes within 500 ms. It can queue one request. The controller resolves
the selector at admission and binds pending work to the current generation
and invocation. The receipt and the pending operation commit together.
The existing reconciliation loop collects the old attempt, verifies
admission and mounts, and checks the new process before completion.
The adapter polls the receipt and never replays the mutation. On an
uncertain response, inspect native state before deciding what to do.
A separately submitted restart is a new operation.

## Reproduction

Use a fresh disposable Debian 13 amd64 guest with systemd, cgroup v2
and the same verified [offline Redis derivative](../v0210/FIXTURE.md)
and [Docker client](../v0230/README.md) as the listing trial.
The tested Rust commit was `a3104936074adddc51458918be8b772dbaae537a`.
Build the CLI, engine and adapter with the locked workspace and the
two helpers for static Linux musl.

```sh
cargo build --release --locked -p skifflet-engine -p skifflet-cli -p skifflet-docker
cargo build --release --locked -p skifflet-init --target x86_64-unknown-linux-musl
```

Use /opt/skifflet-v0240 as the root-owned installation directory.
Install the five executables and the original CLI named docker with
mode 0555. Copy prepare.py and images.json from crates/engine, the
[project](../v0230/inventory.yaml) and [policy generator](../v0230/policy.py)
from validation/v0230, and [adapter.sh](adapter.sh) and [trial.py](trial.py)
from this directory. Stage the same three verified files under blobs.
Use mode 0444 for these inputs. As in the previous trial, prepare next.yaml
by changing only the first maxclients value from 32 to 31. Generate hub.json
with `python3 -IB policy.py` as an unprivileged user. Review both grants
before installing the files as root. Only the original revision receives
a lifecycle grant. The second tests denial.

Reserve unused reader and writer identities, confirm that there is no
Docker daemon, and work only on an idle disposable guest. Run as the lab
operator with the trial files installed.

```sh
cd /opt/skifflet-v0240
install -d -o 0 -g 65526 -m0750 /run/skifflet-v0240-reader
install -d -o 0 -g 65525 -m0750 /run/skifflet-v0240-control
install -d -o 65526 -g 65526 -m0700 /run/skifflet-v0240-client /run/skifflet-v0240-docker
install -d -o 65525 -g 65525 -m0700 /run/skifflet-v0240-admin /run/skifflet-v0240-writer
systemd-run --unit=skifflet-v0240 --collect -p Type=exec \
  --setenv=SKIFFLET_OFFLINE=1 --setenv=SKIFFLET_INVENTORY_PROJECT=inventory \
  --setenv=SKIFFLET_CONTROL_REVISION=d9d1e8adc26bfcd5f2a7f80072e26edb1fd2dfde6b1ad5fd8608e78617d47e85 \
  -p RuntimeDirectory=skifflet-v0240 -p RuntimeDirectoryMode=0700 \
  -p StateDirectory=skifflet-v0240 -p StateDirectoryMode=0700 -p UMask=0077 \
  -p LimitCORE=0 -p MemoryMax=2G -p TasksMax=48 -p Restart=no \
  -p IPAddressDeny=any -p 'IPAddressAllow=127.0.0.1/32 10.42.0.0/23' \
  /opt/skifflet-v0240/skifflet-engine controller
```

Once the controller is ready, stage the local image and set up the contexts.

```sh
./skifflet pull fixture/redis@sha256:1d08193a2eb9285a88374e2e6abc8b4c9f4d29297ee5d02fb29e4ab4746ce8bf
client() {
    uid=$1 home=/run/skifflet-v0240-$2
    shift 2
    setpriv --reuid="$uid" --regid="$uid" --clear-groups --no-new-privs \
      env -i HOME="$home" PATH=/usr/bin:/bin DOCKER_CONFIG="$home/config" ./docker "$@"
}
client 65526 client context create skifflet --docker host=unix:///run/skifflet-v0240-docker/api.sock
client 65525 admin context create skifflet-control --docker host=unix:///run/skifflet-v0240-writer/api.sock
sh adapter.sh reader
sh adapter.sh control
python3 -IBu trial.py
client 65525 admin context rm skifflet-control
client 65526 client context rm skifflet
systemctl stop skifflet-v0240-writer skifflet-v0240-docker skifflet-v0240
```

Verify the ledger, service and socket inventory and firewall baseline.
Retire only the trial socket files and empty runtime directories. If a
check fails, preserve the ledger and verify volume ownership before any
cleanup.

## Recorded evidence

On 2026-12-30 two consecutive full lifecycle runs passed on Debian 13.8
with kernel 6.12.122+deb13-amd64 and Docker CLI build 5457199. The
[read-only suite](../v0230/trial.py) then passed with the paths and
preview version changed to v0.24. The original client ran under
separate temporary configurations. The default stayed unchanged.
Both Redis services used UID 65528, one CPU, 64 MiB, 32 tasks, private
networking without egress or published ports, and synthetic storage.

- Across operations on cache, the queue container ID, invocation, instance,
  Redis PID and process start ticks were unchanged. The test checked both
  Docker and native state. The named volume kept the same ID across removal
  and recreation of the project.
- The control endpoint rejected a different revision under the same
  project name. A stale ID could not stop a replacement. Both the native
  control socket and HTTP endpoint rejected a root peer outside the grant.
- For a lost-response check, a separate Unix client closed its connection
  immediately after sending a restart. Native change history showed the
  original invocation and one completed transition. The test observed
  the new process without replaying the request. A stopped controller
  later produced an explicit failure from the adapter.
- The first pilot checked health before the first probe was observable.
  The test now waits up to 15 seconds for an observation and then requires
  healthy status. The engine does not assume health on launch.
- All 86 Rust tests passed in the guest. Formatting, Clippy and Ruff passed.
  Across pilots, lifecycle tests and regression, the ledger recorded
  36 completed lifecycle receipts (7 starts, 15 stops, 8 restarts and
  6 removals). All 37 attempts were resolved and clean. All nine
  generations were down and SQLite integrity was intact.
- The operator removed the synthetic volumes by confirmed ID after
  checking retention. No test volumes, services, runtime directories
  or listeners remained. The ruleset hash matched the original baseline
  and the guest was not rebooted. The binaries and private ledger were
  retained for review. No release was produced.
