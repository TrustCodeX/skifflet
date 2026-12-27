# ADR 0011 · Transfer supervision before releasing the workload

**Status** Proposed · **Date** 2026-12-27

## Context

[ADR 0004](0004-supervision.md) asks systemd to collect the workload's exit
after the launcher goes away. Linux ties [waiting for an exit](https://man7.org/linux/man-pages/man2/waitpid.2.html)
to parentage. A pidfd identifies a process. Changing the unit's main PID
does not change the process tree. We need to establish both relationships
while the workload is still waiting to start.

## Decision under review

### Establish an owner at every step

1. **Controller** — Commit [local intent](0013-local-state-and-reconciliation.md)
   before asking PID 1 for `skifflet-<invocation>.service`. Keep the controller
   in a separate unit with no stop or restart propagation. A lost reply starts
   reconciliation of the same attempt. In stages 0 and 1 a local test driver
   performs this step and records intent in a file.
2. **Manager** — Start the trusted launcher directly as the initial main
   process. Connect stdout and stderr to the journal. Use a transient
   [service](https://manpages.debian.org/trixie/systemd/systemd.service.5.en.html)
   with `Type=notify`, `NotifyAccess=main` and `Restart=no`. Check the actual
   host parent and the [delegation boundary](0012-cgroup-ownership.md).
3. **Launcher** — Create a waiting process as a sibling of the launcher.
   Stage 0 uses a controlled Linux process. Stage 1 uses the OCI
   [create and start boundary](https://github.com/opencontainers/runtime-spec/blob/v1.3.0/runtime.md#lifecycle).
   Test Youki's [`as_sibling(true)`](https://github.com/youki-dev/youki/blob/v0.9.0/crates/libcontainer/src/container/init_builder.rs)
   and trace the [clone path](https://github.com/youki-dev/youki/blob/v0.9.0/crates/libcontainer/src/process/fork.rs).
   Verify the resulting init has host PPID 1 **before** the launcher exits.
   Inspect intermediate processes as well.
4. **Launcher** — Hold a live pidfd for init. Check host PID and start time,
   boot ID, cgroup, unit and manager invocation ID. Persist creation evidence
   for the reserved Instance. Leave user code blocked on any mismatch.
5. **Launcher and manager** — Test one trusted [notification](https://manpages.debian.org/trixie/libsystemd-dev/sd_notify.3.en.html)
   with `MAINPIDFD=1`, exactly one pidfd, `READY=1` and `NOTIFYACCESS=none`.
   Check membership independently. [systemd](https://github.com/systemd/systemd/blob/v257/src/core/service.c#L4646-L4675)
   can accept a privileged sender's choice of a process outside the unit.
   Keep the launcher alive through processing. A send or barrier alone
   cannot prove acceptance. Read back
   the unit's main PID, invocation, active state and notification restrictions.
   Match the PID to the still-live pidfd, parent, start time and cgroup again.
6. **Launcher** — Persist the handoff and start intent, release exactly once
   and exit promptly. Pass no manager credentials or control descriptors to
   the workload. Application readiness needs its own evidence. Youki's
   [start path](https://github.com/youki-dev/youki/blob/v0.9.0/crates/libcontainer/src/container/container_start.rs)
   can notify init before saving running state. Treat a lost acknowledgement
   as ambiguous. Never repeat start to obtain one.
7. **Manager** — Reap the main process even if it exits first. Invoke a
   bounded `ExecStopPost` writer for the [result](0005-recovery.md).
   Persist `SERVICE_RESULT` and any available `EXIT_CODE` and `EXIT_STATUS`
   with their [documented meaning](https://manpages.debian.org/trixie/systemd/systemd.exec.5.en.html).
   Record whose exit was observed. A launcher failure or a pre-exec death
   cannot establish an application exit. Preserve uncertainty on missing
   evidence. Release references and exercise `CollectMode=inactive-or-failed`.

### Bound failures without a live controller

Propose `TimeoutStartSec=15s` and `TimeoutStopSec=5s` for the fixtures.
Use [`KillMode=mixed`](https://manpages.debian.org/trixie/systemd/systemd.kill.5.en.html)
for a graceful request to the main process and forced cleanup of remaining
processes. Verify the unit is empty after teardown. Record the actual signal.

Before acceptance, an interrupted launch must end in a failed attempt and
bounded teardown. After `READY=1` the startup deadline no longer protects
a waiting init. Give every trial a finite `RuntimeMaxSec` beyond its planned
duration, including controller downtime. Test launcher loss in that gap.
After release, the manager owns the workload through exit. Correlate both
journal streams by unit, invocation and sequence even if the launcher exits
before its final acknowledgement. Keep cleanup retryable.

## Alternatives and consequences

Waiting for reparenting after release races short jobs. A resident monitor
could keep parentage and wait directly but changes the process budget.
Reopen [ADR 0004](0004-supervision.md) if the transfer needs that monitor.

## Validation and rejection criteria

Run the two handoff stages in [ADR 0007](0007-evaluation.md) independently.
Interrupt each numbered boundary, including a stop racing release. Require
proof that PID 1 collected the correct child's result for immediate exits 0
and 42, even after unit collection. Reject early execution, ambiguous exits
in supported cases, lost streams, surviving helpers or unbounded waits.

## Outcome

Open for review. Parentage, notification acceptance and exit attribution
remain hypotheses on the [reference guest](0010-host-compatibility.md).
