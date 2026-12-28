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
6. **Launcher** — Persist the handoff. In the [proposed extension](0021-startup-cancellation-and-deadline.md),
   require a durable release decision for this invocation. Release at
   most once and exit promptly. Pass no manager
   credentials or control descriptors to the workload. Application readiness
   needs its own evidence. Youki's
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

Before the manager accepts the handoff, an interrupted launch must end
in a failed attempt and bounded teardown. After acceptance the manager
owns init through exit, even while init is waiting for OCI start. The
[stage 1 results](#outcome) leave two requirements for a general service.

- **Serialize stop and release.** When cancellation wins before release,
  terminate the waiting init and prevent any later release. If release
  wins or its outcome is uncertain, reconcile the same invocation and
  enforce the stop deadline. Never start a workload just to handle a stop.
  Distinguish cancellation, handled exit, forced teardown and unknown
  outcome using the [available evidence](0005-recovery.md#exit-evidence).
- **Bound the wait for release.** By handoff, a trusted local owner must
  enforce a startup deadline that survives loss of both launcher and
  controller. Retire it on verified progress past the wait or a confirmed
  terminal result, including an immediate exit. Bind any timeout action to
  the boot, unit, manager invocation, Skifflet invocation and verified
  process identity. A late timeout must leave a running service or its
  replacement untouched.

Correlate both journal streams by unit, invocation and sequence even if the
launcher exits before its final acknowledgement. Keep cleanup retryable.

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

Open for review. On one [reference guest](0010-host-compatibility.md),
the [revised OCI series](../../experiments/stage1/results/README.md#what-changed)
verified 609 handoffs with host PPID 1 and the same init as systemd's main
process. All 404 short jobs retained the correct exit after unit collection,
including 202 exits with code 42. These observations cover Youki
`libcontainer` 0.9.0 and one controlled executable.

### Stop during OCI startup

PID 1 can accept `MAINPIDFD=1` and `READY=1` before the application executes
or installs its SIGTERM handler. The [direct-stop series](../../experiments/stage1/results/direct-stop.csv)
ended early after 148 attempts. All four failures occurred among the 18
stops racing release. Three timed out and ended in SIGKILL despite markers
on both stdout and stderr. One exited 0 without either marker. All four
had a manager result. The [failure analysis](../../experiments/stage1/results/README.md#the-failure-that-changed-the-experiment)
leaves the exact point of signal delivery unknown.

The revised fixture moved handler installation from just before the
first write to after both writes. A one-shot
[`ExecStop` observer](../../experiments/stage1/src/stop.rs) checked the
invocation, pidfd, process start time, cgroup and executable identity. It
waited up to one second for a caught or ignored SIGTERM disposition and
recorded expiry separately. Only systemd sent stop signals. `ExecStopPost`
remained responsible for the durable result.

All [811 revised trials](../../experiments/stage1/results/debian-13-amd64.csv)
met their expected outcomes. All 101 racing stops saw the handler on the
first sample. The [overlap harness](../../experiments/stage1/overlap.py)
deliberately requested stop before allowing release. All [100 attempts](../../experiments/stage1/results/overlap.csv)
required a wait, produced both markers and exited 0. This ordering tested
the observer while leaving cancellation policy open. Changing the handler
and observer together prevents attributing the improvement to either one
alone. Signal disposition cannot establish application readiness.

### Launcher loss before OCI start

In the [stage 0 `ready` case](../../experiments/stage0/results/README.md#what-happened),
launcher death closed the gate and the waiting process exited 125. In
[stage 1](../../experiments/stage1/results/README.md#limits), killing the
launcher after handoff but before `Container::start` left init waiting on
Youki's local start socket. The unit was already active. Its
`TimeoutStartSec=15s` had ceased to apply.

The [fixture](../../experiments/stage1/run.py) used `RuntimeMaxSec=6s` to
trigger shutdown, with `TimeoutStopSec=5s` for stop handling. All 101
`ready` trials in the revised series ended in the expected timeout and
SIGKILL without either marker. The `force` case produced the same manager
result after the application ran, wrote both markers and ignored SIGTERM.
Attribution therefore depends on evidence of the launch phase.

A fixed runtime limit would also terminate a healthy long-lived service.
[ADR 0021](0021-startup-cancellation-and-deadline.md) proposes arming
a manager timer before step 5 and serializing cancellation with release
at step 6. A release decision cannot prove that init left the start
socket. Safe expiry during concurrent execution remains open.
[ADR 0007](0007-evaluation.md#regression-tests-for-the-oci-handoff)
defines the tests for both decisions.
