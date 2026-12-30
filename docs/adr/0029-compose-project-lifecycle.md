# ADR 0029 · Reconcile Compose projects through the local controller

**Status** Proposed · **Date** 2026-12-28

## Context

A second [Compose up](https://docs.docker.com/reference/cli/docker/compose/up/)
can reuse existing containers or replace ones whose configuration changed.
Restarting a process, recreating a container and retrying a lost request
have different effects on identity and data. A project also adds startup
conditions that cannot be inferred from the running process list.

## Decision under review

Use a native project planner above the [local controller](0020-integrated-rust-engine.md).
It consumes the [normalized project](0025-compose-compatibility.md) and
constructs an ordered set of typed actions. The controller authorizes each
action and owns reconciliation. Keep one execution path for native clients
and [API clients](0030-docker-engine-api.md).

### Map project and runtime identity

| Identity | Lifetime |
| --- | --- |
| Project | Effective [project name](https://docs.docker.com/compose/how-tos/project-name/) under a trusted operator scope and engine context. Detect conflicting ownership before adoption. |
| Service | Trusted domain, environment, project namespace and Compose service key. Preserve the original key independently of generated names and aliases. |
| Workload | One replica slot within that Service. Keep separate slots for scaled replicas and unique IDs for one-off jobs. |
| Container | Stable object ID for a created generation, including its resolved image, writable root and mount references. Retain on stop/start. Replace on recreation. |
| Invocation and Instance | Fresh invocation on each deliberate start. Confirm a fresh Instance on successful OCI creation. Controller recovery and request retries preserve both. |

A created container can remain stopped without a live Instance. Its ID is
distinct from a systemd invocation, a Skifflet invocation and a PID.
Record the effective service revision, image digest and dependency inputs
that affect recreation. Keep project labels for compatible listing and
filtering. Verify ownership against durable records before mutation.

### Plan and recover an operation

1. Scope a request receipt to caller, project and operation key. Commit the
   normalized revision, command options, observed generation and action
   IDs. An identical retry returns the same operation. Reject a changed
   input under the same key. A new `up` gets a fresh plan even when all
   actions resolve to reuse. Keep secret values out of the plan. Use
   authorized version references for [configs](https://docs.docker.com/reference/compose-file/configs/)
   and [secrets](https://docs.docker.com/reference/compose-file/secrets/).
   Reject unsupported delivery or access modes.
2. Check conflicts, resource capabilities and dependency cycles before
   applying the native plan. Serialize conflicting project changes. Use
   per-resource reservations for shared names and ports across projects.
   Recheck generations at execution. Never hold a transaction while
   waiting for health or an external action.
3. Reconcile [images](0026-image-management-and-oci-storage.md),
   [storage](0027-volumes-and-bind-mounts.md) and [networks](0028-networking-and-ports.md).
   Preserve compatible objects on repeated `up`. Distinguish scale changes,
   explicit recreation and changed configuration. Respect explicit orphan
   handling. Never delete an unrelated project by matching a name prefix.
4. Persist each result independently. After interruption, inspect the
   original receipt and owned objects before resuming. Report partial
   success and pending actions. Compensate only verified, reversible
   changes from this operation. Block conflicting updates on ambiguity.

### Separate startup order from runtime dependencies

Honor [Compose startup conditions](https://docs.docker.com/compose/how-tos/startup-order/)
for the selected project. A started dependency needs a confirmed start,
a healthy dependency needs a current health result for that generation,
and successful completion needs the matching exit 0. Test optional
dependencies, explicit dependency restarts and reverse shutdown order.
Do not count a stale probe, an active unit or a missing result as success.

Health commands run inside the intended workload's isolation and resource
limits. Preserve intervals, retries, start periods, timeouts and disabled
checks. Keep probe results separate from the main process exit. Keep
project waits separate from the [OCI startup deadline](0021-startup-cancellation-and-deadline.md).
Only the controller applies an admitted restart policy. Distinguish an
operator stop, process failure, retry limit and controller recovery.
Never let systemd independently create a replacement.

Compare the effects of an unchanged `up`, `restart` and forced recreation.
Restart keeps the existing container's settings and writable root.
Recreation applies the new revision and replaces that root. Named volumes
survive both. Keep `run` port publication opt-in and check its exit status
independently of the service replicas.

Record `depends_on` as an ordering condition. Preserve links and aliases
as configuration evidence. Only a declared operation contract can make
a provider Interface required for a caller. A running database behind a
healthy check can still be unreachable from web. Keep this distinction
in [impact analysis](0009-consumer-reachability-and-impact.md).

### Qualify concurrency before live updates

[ADR 0055](0055-concurrent-compose-projects.md) proposes replacing the
single active project restriction with scoped reservations. Every
prerequisite must be evaluated by provider identity, independent of its
position in the plan. [ADR 0058](0058-project-reconciliation.md) then
uses the recorded service revisions to distinguish a no-op update, a
restart and replacement. A partially applied revision must expose each
service's actual generation and the remaining actions.

## Alternatives and consequences

Generating systemd dependencies for the whole project would couple
workload supervision to project ordering. A second scheduler could race
local recovery. Reusing the controller requires explicit project receipts,
a container layer above invocations and a visible partial-failure model.
Disable new plans on incompatibility while preserving local inspection
and safe recovery of existing attempts.

## Validation and rejection criteria

Compare the [reference project](0025-compose-compatibility.md#first-acceptance-project)
with the pinned client. Check repeated `up`, `create`, `start`, `stop`,
[restart](https://docs.docker.com/reference/cli/docker/compose/restart/),
recreation, scaling, `ps`, logs, exit status, [run](https://docs.docker.com/reference/cli/docker/compose/run/),
[exec](https://docs.docker.com/reference/cli/docker/compose/exec/) and
[down](https://docs.docker.com/reference/cli/docker/compose/down/).
A one-off job gets its own container. An exec session cannot replace the
main Instance. Test a failed migration, health timeout, stale health after
replacement, a crash during teardown and two concurrent updates. Reject
duplicate starts, premature dependents, silent partial success, unexpected
loss of state or cross-project cleanup.

## Outcome

Proposed. The [Linux alpha](0024-alpha-release-criteria.md) retains fixed
workloads and explicit starts. The [counter trial](0043-compose-counter.md)
proposes a bounded test of four project operations. The
[service trial](0044-compose-services.md) proposes invocation-scoped
health checks and bounded controller retries for two real servers.
