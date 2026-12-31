# ADR 0030 · Offer Docker Engine API compatibility through an optional local adapter

**Status** Proposed · **Date** 2026-12-28

## Context

Keeping a Compose file unchanged and keeping the original Docker Compose
client are [separate claims](0025-compose-compatibility.md). The unmodified
client expects the [Docker Engine API](https://docs.docker.com/reference/api/engine/),
including negotiated versions, object identities, errors and streams.
The [native protocol](0022-local-api-and-cli.md) uses explicit invocation
IDs and mutation receipts. Clients may send a sequence of independent
HTTP requests without supplying an equivalent request key.

## Decision under review

Keep the adapter disabled by default. Run it as a separate process on a
private, explicitly configured Unix socket. Use a dedicated test context.
Never take over the host Docker socket, switch the user's active context
or relay an unknown request to another daemon. Exclude TCP listeners,
workload access, registry credential storage and remote control.

Authenticate the local peer and preserve the caller's authorized scope
through the controller boundary. Require that the controller can verify
the delegated identity. Deny operations if that binding is unavailable.
Treat socket access as privileged. The adapter has no direct access to
systemd, runtime state, database files or the catalog's write path.

### Select the adapter explicitly

Install the [adapter separately](0037-cross-platform-packaging.md).
Use a socket distinct from both the private alpha endpoint and the
[public native API](0034-public-api-and-rust-client.md). A future operator
could create a dedicated [Docker context](https://docs.docker.com/engine/manage-resources/contexts/)
for that socket and run `docker --context skifflet ps`. Plain `docker ps`
would target Skifflet only when the client resolves to that endpoint.
Do not install a shell alias or change the default context. A missing
adapter must fail the request without contacting another engine.

Start with discovery and read-only container inventory. Docker lists
container generations, including stopped objects with `ps -a`. Native
`skifflet ps` lists active or unresolved attempts in the alpha. Require
the [container identity model](0029-compose-project-lifecycle.md#map-project-and-runtime-identity)
before exposing Docker inventory. A renamed command cannot supply it.

On macOS, keep the adapter on the host. Require verified delegation through
the [guest channel](0035-persistent-macos-vm.md). On either platform,
translate into authorized native requests. The native CLI and Desktop
must still work when the adapter is absent.

### Define a client and version matrix

Pin the Docker CLI, Compose plugin, Engine API range and host profile for
each comparison. Derive the required exchanges from synthetic projects
and a reference Engine. Record method, route template, status and redacted
response shape. Exclude authorization headers, raw bodies, environment
values and credentials from traces.

| Surface | Required observations before a claim |
| --- | --- |
| Discovery | Ping, version negotiation, minimum and maximum versions, versioned paths, info and unsupported-version behavior. |
| Inventory | Image, container, volume and network list and inspect. Resolve IDs, names, labels, filters and project scope consistently. |
| Changes | Create separately from start. Exercise stop, restart, wait, remove, network attachment and resource conflicts. Check status codes and error objects. |
| Long-lived exchanges | Events, logs, attach and exec. Verify ordering, framing for TTY and non-TTY, exit status, cancellation, disconnect and backpressure. |
| Optional backends | Pull, build and provider operations each need independent evidence. Decline unsupported capabilities and never synthesize successful responses. |

Advertise only a reviewed version range for the declared client profile.
Reject unsupported options with a deterministic compatible error before
applying the affected request. Do not claim complete Engine coverage
from a working Compose client.

### Keep one owner for each action

Translate supported requests into typed commands for the
[project and container model](0029-compose-project-lifecycle.md).
A container ID survives stop and start. Bind process-specific operations
to the current invocation at admission. Preserve the observed generation
through a wait or a delayed stop. An old stream must never switch to a
replacement sharing the same name.

Record an internal receipt for each accepted mutation. After a lost
reply, reconcile an identified request against durable state. Do not
deduplicate two intentional creates by payload similarity. If a repeated
request lacks a reliable correlation key, apply the operation's documented
conflict or idempotency behavior and expose uncertainty. Never replay an
ambiguous start behind the client's back.

The original client owns project planning and ordering. The adapter sees
individual requests and cannot promise the native planner's whole-project
preflight. A successful client-side `config` command can bypass the
adapter entirely. Test actual API exchanges before reporting compatibility.
Report resources left by earlier successful requests when a later one
fails. Preserve the client's ability to inspect and tear down
its own objects. Bound open connections, message sizes, queues and stream
lifetimes. Losing a reader must never stop the workload.

## Alternatives and consequences

Native Compose support alone avoids maintaining a second protocol but
requires changing command invocations. Embedding the API server in the
controller expands the failure domain. An optional adapter adds a process
and compatibility maintenance only when enabled. Measure that cost
separately. Stop the adapter to withdraw API access. Local units, results
and native recovery must remain available.

## Validation and rejection criteria

Run the [original-client comparisons](0038-docker-conformance.md) in an
isolated context with an unmodified pinned client. Verify `ps` and `ps -a`
first. Check that another context still targets its own engine and that
the operator's default is unchanged. Qualify Compose separately. Compare `up`,
`ps`, `logs`, `exec`, `restart` and `down` against the reference Engine.
Include interrupted replies, stale IDs, denied peers, a slow event reader,
adapter restart, state recovery and an unsupported request midway through
a project. Verify that existing containers remain intact and that the
default native profile works with the adapter absent. Reject privilege
expansion, credential leakage, duplicates, fabricated capability claims
or a need for a Docker daemon on the Skifflet side.

## Outcome

Open for review. [ADR 0060](0060-read-only-docker-inventory.md) and the
[Linux trial](../../validation/v0220/README.md) qualify the original
Docker CLI for scoped, read-only project listings. The adapter remains
optional. [ADR 0061](0061-observe-docker-project.md) covers the
[observed command subset](../../validation/v0230/README.md) for inspect,
images, logs, stats, network ls and volume ls. The [first alpha](0024-alpha-release-criteria.md) keeps its
private native interface. [ADR 0062](0062-docker-container-lifecycle.md)
adds an independent [lifecycle trial](../../validation/v0240/README.md)
for start, stop, restart and removal. [ADR 0063](0063-docker-pull-create-run.md)
records [standalone client evidence](../../validation/v0250/README.md)
for a digest pull, creation, non-TTY output, execution and wait.
[ADR 0064](0064-public-docker-jobs.md) qualifies tag resolution,
custom arguments and bounded stdout and stderr in a separate
[public Hub trial](../../validation/v0260/README.md).
[ADR 0065](0065-docker-interactive-terminal.md) covers a dedicated
[terminal profile](../../validation/v0270/README.md) for interactive run and exec.
[ADR 0066](0066-docker-run-resources.md) adds a separate
[Docker run trial](../../validation/v0280/README.md) for named volume reuse,
environment assignments and loopback publication.
[ADR 0067](0067-docker-standalone-services.md) extends standalone jobs
with [long-lived services](../../validation/v0290/README.md), configurable
resource sets and a stop operation bound to the current invocation.
[ADR 0068](0068-standalone-restart-and-init.md) adds an opt-in init and
[bounded service recovery](../../validation/v0300/README.md) under a stable
container ID. Only the native controller schedules new invocations.
[ADR 0070](0070-installed-docker-adapter-and-execution-policy.md)
covers the [installed adapter](../../packaging/v0320/README.md) and
persistent authorization at the controller.
[ADR 0071](0071-terminal-access-and-policy-administration.md) covers
[direct terminal access](../../validation/v0330/README.md) for a selected
login. Policy administration remains on the native operator API.
The original Compose plugin remains untested.
