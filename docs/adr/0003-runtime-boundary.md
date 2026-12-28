# ADR 0003 · Embed Youki's libcontainer in a short-lived Rust launcher

**Status** Proposed · **Date** 2026-12-27

## Context

Skifflet needs a way to create a Linux container from an OCI bundle.
The [OCI lifecycle](https://github.com/opencontainers/runtime-spec/blob/v1.3.0/runtime.md)
describes creation, start, state, signals and deletion. It leaves higher-level
policy to the engine. In the common [containerd architecture](https://github.com/containerd/containerd/blob/main/docs/runtime-v2.md),
a resident shim invokes the runtime executable.

## Decision under review

Use Rust for the engine. Test a short-lived launcher mode of the same executable
that links Youki's `libcontainer` directly. The target path has no dependency
on a running Docker or containerd daemon, a containerd shim or a separate
`runc` or `youki` executable.

Keep a process boundary between the long-running controller and the launcher.
The controller validates intent and asks systemd to start a unit. The
launcher receives an immutable invocation identifier, loads a validated bundle,
creates the container and coordinates start with the supervisor. A separate
short-lived cleanup invocation may be needed after exit.

| Component | Responsibility |
| --- | --- |
| Controller | Validate the Service contract, order local operations and reconcile Instances with invocations |
| Launcher with libcontainer | OCI creation and start, process setup and handoff |
| systemd and journald | Proposed supervision and output handling in [ADR 0004](0004-supervision.md) |
| Cleanup invocation | Remove runtime resources for the completed invocation after evidence is saved |

### Keep service contracts in the controller

The controller maintains the local [service model](0008-live-service-catalog.md#service-model).
It associates the validated declaration revision, including Interfaces and
Dependencies, with the attempt before launch. The launcher needs the validated
runtime inputs and invocation ID. It never resolves remote Dependencies or
receives catalog credentials. The controller can recover the Instance binding
from local evidence if it misses the creation event.

A future host reporter could read reconciled state asynchronously. A slow or
absent reader must never block process creation, handoff, exit capture or
cleanup. The launcher must still exit after handoff.

A future [image worker](0026-image-management-and-oci-storage.md) can
supply a verified root. The controller must still approve the effective
command, mounts, namespace and policy. Keep Compose parsing, registry
credentials and build contexts outside the launcher.

## Why a separate process?

The [upstream example](https://github.com/youki-dev/youki/blob/v0.9.0/crates/libcontainer/examples/run.rs)
demonstrates direct embedding. The [builder](https://github.com/youki-dev/youki/blob/v0.9.0/crates/libcontainer/src/container/builder_impl.rs)
can change attributes of the calling process, including its OOM score adjustment
and dumpability. We want those effects confined to a single launch. The
[Youki entry point](https://github.com/youki-dev/youki/blob/v0.9.0/crates/youki/src/main.rs)
also performs executable protection outside the library. The launcher must
account for this before executing any workload.

The [stage 1 launcher](../../experiments/stage1/src/main.rs) embedded
`libcontainer` 0.9.0. The [recorded build](../../experiments/stage1/results/README.md#environment-and-reproducibility)
identifies the tested inputs. Repeat the CLI protection comparison and
dependency review for the [integrated engine](0020-integrated-rust-engine.md)
and each change to the selected revision or feature set.

## Alternatives and consequences

- Invoking the Youki CLI retains its startup protections and simplifies
  upgrades. It adds a separately versioned executable and makes the handoff
  depend on its command-line contract.
- Calling the library in the controller avoids a launch process but shares
  process attributes with unrelated work.
- Keeping containerd provides image management and a mature lifecycle API.
  It remains a useful baseline if the proposed split proves unreliable.

The project would own integration, cleanup and dependency updates. A single
distributed executable would still depend on compatible host facilities.

## Rejection criteria

Prefer the CLI or an existing runtime stack if embedding cannot preserve
the required [isolation properties](0006-isolation.md), if each launcher
must remain resident, or if cleanup requires an undocumented library contract.
