# ADR 0012 · Give each invocation one delegated cgroup subtree

**Status** Proposed · **Date** 2026-12-27

## Context

The [handoff](0011-process-ownership-and-lifecycle.md) depends on the
workload staying inside its service. A second runtime manager could move
init into a different scope. A workload at its own PID or memory limit
could also prevent the result writer from running. Both failures can look
like a lost exit.

## Decision under review

### Assign each part of the hierarchy

Use the unified [cgroup v2 hierarchy](https://docs.kernel.org/6.12/admin-guide/cgroup-v2.html).
Follow the [systemd delegation rules](https://systemd.io/CGROUP_DELEGATION/).
PID 1 owns the slice, service boundary and outer limits. The controller runs
in a separate service. Request [`Delegate=cpu memory pids` and `DelegateSubgroup=launcher`](https://manpages.debian.org/trixie/systemd/systemd.resource-control.5.en.html).
Read the actual unit path from the manager. The following layout is illustrative.

```text
skifflet.slice/
  skifflet-<invocation>.service/    delegation boundary, no direct processes
    launcher/                      temporary trusted launcher
    workload/                      init and its descendants
    .control/                      manager control processes when needed
```

Verify launcher placement and an empty boundary before enabling controllers
for children. The launcher coordinates all writes for the workload branch,
including writes through the embedded library. Enable only the required
controllers in the delegated node's `cgroup.subtree_control`. Leave manager
properties, reserved names and all ancestors to systemd. Never expose a
writable hierarchy to the fixture. Verify the result writer's actual location
outside `workload/` even on failed startup.

### Constrain the runtime path

For the privileged host setup in [ADR 0006](0006-isolation.md), test the
[Youki builder](https://github.com/youki-dev/youki/blob/v0.9.0/crates/libcontainer/src/container/init_builder.rs#L249-L256)
with `with_systemd(false)` and no new user namespace. A user namespace can
select the systemd driver even with that flag. The [systemd manager](https://github.com/youki-dev/youki/blob/v0.9.0/crates/libcgroups/src/systemd/manager.rs)
can request an additional transient unit. Reject a second scope.

Derive the OCI `linux.cgroupsPath` from the verified service path and the
fixed `workload` leaf. Reject any other destination. Pre-create the empty
leaf and apply limits before attaching init. In the candidate
[filesystem driver](https://github.com/youki-dev/youki/blob/v0.9.0/crates/libcgroups/src/v2/manager.rs#L223-L229),
an existing path takes the attach branch. The [creation branch](https://github.com/youki-dev/youki/blob/v0.9.0/crates/libcgroups/src/v2/manager.rs#L119-L166)
can try to enable controllers from the root down. Require protection against
writes above the boundary even if the leaf disappears. Trace attempted writes
during creation, failure and deletion. A final path check alone misses them.

### Reserve capacity for teardown

Propose these budgets for small correctness fixtures. Check the effective
limits including ancestors and record swap policy before release.

| Resource | Unit limit | Workload limit |
| --- | --- | --- |
| CPU | `CPUQuota=100%` | `cpu.max = 50000 100000` |
| Memory | `MemoryMax=256M` | `memory.max = 67108864` |
| Tasks | `TasksMax=128` | `pids.max = 32` |

The difference gives trusted helpers headroom. It cannot guarantee capacity
under parent or host exhaustion. Capture counter deltas, including
`memory.events` and `pids.events`, and the manager result. A signal alone
cannot prove an out-of-memory kill.

After termination, confirm identity and `populated 0` in the workload's
`cgroup.events` before removing the leaf. Transfer cleanup ownership once the
launcher is gone. Recheck on retry. An already collected unit requires
[reconciliation](0013-local-state-and-reconciliation.md) before touching
remaining resources. Never recreate a missing leaf to clean it up.

## Alternatives and consequences

A separate scope would split supervision and resource accounting. Letting
systemd own every leaf would simplify delegation but require a different
runtime integration. Revisit that option if the filesystem driver cannot
stay confined. Rootless execution needs a separate review.

## Validation and rejection criteria

In the disposable guest, test controller denial, a missing leaf, PID
exhaustion, memory pressure, forced stop and repeated cleanup. Check a
neighboring invocation throughout. Reject ancestor writes, misplaced tasks,
effective limits weaker than requested, interference with the neighbor,
missing required results or leaked resources.

## Outcome

Open for review. The [revised OCI series](../../experiments/stage1/results/README.md#what-changed)
checked workload placement and limits. All 811 result writers ran in
`.control`, including after the [pre-start timeout](0011-process-ownership-and-lifecycle.md#launcher-loss-before-oci-start).
In [stage 4](../../experiments/stage4/results/README.md), all 35 exit
records including the five neighbors came from `.control`. Workload
memory and task exhaustion left the neighboring streams intact. The
selected traces cannot exclude every possible ancestor write. Concurrent
leaf removal during attachment and guest-wide exhaustion remain open.

Keep the [proposed deadline helper](0021-startup-cancellation-and-deadline.md)
outside the workload leaf. It must not become another cgroup writer.
Check its ability to complete under workload pressure independently of
the exit writer.
