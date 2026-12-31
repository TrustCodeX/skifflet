# ADR 0077 · Operate a private single-host HTTP pilot

**Status** Proposed · **Date** 2026-12-31

## Context

The CLI trials measure behavior over short windows. A sustained synthetic
workload can show idle costs, sampling gaps, restarts and resource drift.
The approved pilot is independent of existing deployments on the host.

## Decision under review

Use the upstream Linux engine with one root-owned offline Compose policy,
private state, a root-only Unix socket and a pinned, non-root Rust HTTP
workload. Reserve an exclusive systemd unit namespace, state directory,
loopback port and cgroups. Keep the existing default runtime, registry
configuration, firewall, public routes and other workloads untouched.

Use a private network with no default route. Expose one loopback HTTP
endpoint to the operator through SSH. No shared data, real credentials or
external traffic. Bound the application to half a CPU, 64 MiB and 32
tasks with a read-only root. Enable the verified controller and workload
at boot. Reconcile on restart through the engine and retain the ledger.
Never reuse state with a different binary or policy.

Sample synthetic responses and cgroup counters locally every 30 seconds.
Bound retention. Record host telemetry before starting and compare equal
time windows using the same sources. Label existing replicas separately.
Missing observations are unknown, not zero. Do not infer causation from
host-wide averages on a shared host.

## Alternatives and verification

Public failover or integration with an existing fleet could change
customer traffic. Defer both to a separate decision. Verify digest,
isolation, actual cgroup limits, HTTP identity, collection, recovery
without reboot and coexistence. Provide a reversible stop and disable
procedure. Keep operational files and telemetry private. If ownership or
isolation cannot be established, leave the pilot disabled.

## Shared host qualification

Some kernels initialize a new network namespace with forwarding enabled.
A controller-only network override cannot guarantee the state of its
child namespaces. Keep the default refusal in upstream builds. In the
pilot build, initialize forwarding to zero only inside the newly created
resolver namespace and the verified private workload namespace. Require
the expected namespace inode, distinct from PID 1 and the controller,
the expected interfaces and no default route before writing. Read back
and refuse startup on any mismatch. Keep the inherited host setting intact.
The inherited listener remains bound exclusively to host loopback.
