# ADR 0004 · Test systemd supervision without a resident shim

**Status** Proposed · **Date** 2026-12-27

## Context

When the controller dies, someone must still own the workload, deliver stop
signals, observe its exit and keep its output streams open. A PID identifies
a process for a time. It does not transfer the right to collect its exit
status. Linux [wait semantics](https://man7.org/linux/man-pages/man2/waitpid.2.html)
make this distinction observable.

## Decision under review

Ask the system manager to start a transient `.service` for each invocation.
Use a separate unit for the controller. Stopping or upgrading the controller
must leave workload units running. A systemd service unit has a main process
and a result.
A [scope](https://man7.org/linux/man-pages/man5/systemd.scope.5.html) groups
existing processes but has no main process whose exit it can report.

A resident shim means a host-side process that stays alive for the lifetime
of a single container to supervise it. A unit consumes manager resources even
when it introduces no such process. Count those resources in the comparison.

### Separate supervision from availability

One logical [Service](0008-live-service-catalog.md#service-model) may have
several Instances, each supervised in its own unit. The unit belongs to one
invocation. Its active state alone cannot establish that an Interface is
ready or reachable by a particular consumer. A job with no Interface can
finish successfully without ever accepting traffic.

For example, if the controller stops reporting while the process continues,
the catalog may lose fresh evidence. systemd must continue supervising the
same process. Never turn a declared Dependency into a systemd ordering,
restart or stop relationship implicitly.

For [Compose projects](0029-compose-project-lifecycle.md), the controller
evaluates explicit startup conditions and restart policy. Keep unit
restart disabled. Each authorized process restart gets a new invocation
and unit. Recovering the controller leaves the running invocation intact.

## Proposed handoff

1. The controller persists intent and requests a uniquely named service.
   systemd starts the launcher as its initial main process. Keep restart
   disabled and set explicit startup and shutdown deadlines.
2. The launcher creates the workload in the service's delegated cgroup subtree.
   Keep systemd in charge of the unit and use one writer below the delegation
   boundary. Check actual cgroup membership. A runtime-created sibling scope
   outside the unit would invalidate this design.
3. Before releasing user code, identify the container init process as seen
   from the host. Test a synchronized main-process handoff using
   [sd_notify](https://man7.org/linux/man-pages/man3/sd_notify.3.html)
   and `MAINPIDFD=1` on hosts that support it. Verify manager acceptance of
   the intended process. A successful message send alone is insufficient.
4. Verify host PPID 1 before release and preserve the actual exit even if
   init exits before the launcher returns. Restrict notification authority
   to the trusted startup path. A confirmed handoff establishes supervision.
   OCI release, application exec, signal handling and Interface readiness
   each need their own evidence.
5. Send stdout and stderr directly to the
   [journal](https://man7.org/linux/man-pages/man8/systemd-journald.service.8.html)
   through inherited descriptors. Verify both streams after detachment.
   Correlate records by unit and invocation. The controller owns no output pipe.
6. Have the manager trigger bounded result capture and cleanup on termination.
   See [ADR 0005](0005-recovery.md) for missing results and retries.

## Evidence and open questions

The [process series](../../experiments/stage0/results/README.md) passed
811 trials. The [revised OCI series](0011-process-ownership-and-lifecycle.md#outcome)
verified 609 handoffs. In [stage 2](../../experiments/stage2/results/README.md),
100 graceful and 100 forced controller recoveries preserved the running
process and both numbered streams. The [cost trial](../../experiments/stage5/results/README.md)
found no resident Skifflet shim at 100 sleeping jobs.

The OCI stop observer relied on a cooperative fixture. The startup timeout
ceased to apply after handoff. [ADR 0021](0021-startup-cancellation-and-deadline.md)
proposes a separate deadline and a cancellation policy. Check both against
the [delegation boundary](0012-cgroup-ownership.md) before generalizing
these results.

## Alternatives and consequences

A controller acting as parent concentrates supervision in a process that
must also be replaceable. A resident monitor per container makes exit and
terminal handling simpler, at a measurable process cost. The proposed design
trades portability for reuse of the host service manager.

Reject this proposal if any required exit result is ambiguous in a supported
case, if a controller restart interrupts a workload, or if reliable I/O needs
a resident helper. Revisit the monitor alternative explicitly before expanding
the scope.
