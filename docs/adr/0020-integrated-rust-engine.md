# ADR 0020 · Integrate the Linux engine around one local lifecycle

**Status** Proposed · **Date** 2026-12-28

## Context

The [OCI launcher](../../experiments/stage1/results/README.md) handed a
waiting init to PID 1. The [Rust controller](../../experiments/stage2/results/README.md)
recovered one known replica. The [cost trial](../../experiments/stage5/README.md)
used a different Python controller for up to 100 jobs. The
[local reader](../../experiments/stage6/results/README.md) observed a
replacement. No single engine performed all four tasks.

A developer should be able to start two replicas, lose the controller,
recover both identities and replace just one replica. A stalled catalog
reader must make no difference to that sequence.

## Decision under review

Target one [Debian amd64 guest](0010-host-compatibility.md) with systemd
as PID 1 and unified cgroup v2. Start with [reviewed OCI bundles](0002-workload-boundary.md)
under the [existing isolation policy](0006-isolation.md). Keep the
experiments and their recorded inputs as independent regression references.
Propose a Rust workspace with one versioned Linux executable and distinct
process roles. Sharing types must confer no authority.

| Role | Owns | Lifetime |
| --- | --- | --- |
| Local client | [Operator requests and presentation](0022-local-api-and-cli.md) | One command |
| Controller | Admission, request deduplication, desired state, reconciliation and the sole SQLite writer | One per host, replaceable |
| Launcher | Validated descriptor, [embedded Youki](0003-runtime-boundary.md), creation and one authorized start attempt | One invocation through handoff and release |
| System manager and journal | Unit, main process, [delegation](0012-cgroup-ownership.md), stop, reaping and output | Existing host services |
| Trusted helpers | [Startup deadline](0021-startup-cancellation-and-deadline.md), exit publication and owned cleanup in separate operations | Bounded per operation |
| Optional reader | [Catalog projections](0023-versioned-catalog-reports.md) from committed observations | Independently disposable |

Use private manager entry points for privileged roles. Validate their
invocation descriptor and execution context independently of the mode
name. The public client cannot select a helper, pass a filesystem path
to privileged code or acquire the controller's authority.

### Recover the same attempt

1. Authorize the caller, validate the fixed profile and persist intent in
   one shared [host ledger](0013-local-state-and-reconciliation.md).
   Serialize mutations per workload. Never hold a write transaction
   across manager, runtime, journal or reader I/O.
2. Request a unique unit. Bind an Instance only to confirmed creation.
   Preserve a separate record of manager ownership, the launch decision,
   execution evidence and any reported readiness. A fast job can finish
   before anyone observes it running.
3. Preserve the result outside the controller and import it idempotently.
   Reconcile after a crash by enumerating owned units and outstanding
   records. The operator supplies no PID, runtime directory or live handle
   to help recovery. Quarantine conflicts. Keep missing outcomes unknown.
4. Verify identity and absence of live descendants before cleanup. Publish
   bounded read-only snapshots after reconciliation. No reporter, network
   acknowledgement or dependency lookup belongs on this path.

Keep the installed helper revision available until its attempts finish.
For the first profile, refuse an incompatible upgrade with live units or
pending evidence. Record the executable, library lock, policy and schema
versions for each run. Exclude live upgrades and automatic replacement.

### Leave room for Compose without requiring it

The first engine must work with a prepared bundle alone. A later
[project planner](0029-compose-project-lifecycle.md) can submit typed
actions to the same controller. Separate a container generation and its
resource references from the invocations it starts. Keep acquisition of
[images](0026-image-management-and-oci-storage.md), [mounts](0027-volumes-and-bind-mounts.md)
and [network bindings](0028-networking-and-ports.md) outside the launcher.
Record ownership and verify the prepared inputs before OCI release.

The [Docker API adapter](0030-docker-engine-api.md) is optional. A native
start must require neither that adapter nor a project planner, registry
connection or catalog. These boundaries guide design review without
adding Compose operations to the stage 9 experiment.

### Separate the engine from its distribution

The single executable fixes the roles and revision for this experiment.
Under the [product proposal](0033-product-architecture.md), a separately
installed client would submit requests through the
[documented API](0034-public-api-and-rust-client.md). Keep the launcher,
trusted helpers and controller at a compatible revision. The CLI, Desktop
and Docker adapter acquire no private entry points through packaging.

On a [persistent Mac guest](0035-persistent-macos-vm.md), Linux still owns
every invocation. The host manager owns the VM and host grants only.
Closing a client must leave the workload intact. Stopping the entire guest
is a separate operation with explicit consequences for all its workloads.
Verify that distinction independently of Linux controller recovery.

## Alternatives and consequences

Keeping the drivers independent is useful for comparison but leaves startup,
recovery and reporting with different semantics. Embedding the runtime in
the controller would share process state across launches. A resident shim
could simplify ownership at a per-workload cost. Revisit that trade if the
[handoff](0011-process-ownership-and-lifecycle.md) cannot be made reliable.
A single executable also increases the importance of testing role isolation.

## Validation and rejection criteria

After the startup criteria pass and scope is approved, exercise the same
binary and ledger with concurrent replicas and short jobs. Kill and restart
the controller, lose replies, interrupt imports and cleanup, lock and
exhaust storage, and reboot the guest in separate cases. Require continuous
numbered output from surviving replicas, distinct new identities for new
attempts and one canonical result for each supported exit with intact
storage. Compare disabled and stalled reporting.

Reject duplicate execution, loss of a confirmed binding, interference with
a neighbor, a resident launcher, or a dependency on Docker, containerd or
a remote service. Preserve evidence and revert to isolated experiments if
integration fails. Never silently switch supervision strategies.

## Outcome

Open for review. [ADR 0024](0024-alpha-release-criteria.md) separates the
proposed Linux milestone from the [Apple silicon trials](0015-macos-linux-guest.md).
The [stage 9 trial](../../experiments/stage9/results/README.md) recovered
two replicas and short jobs through one controller. Its polling loop and
unread snapshot test leave sustained reporting pressure open.
