# ADR 0021 · Serialize startup cancellation and bound the wait after handoff

**Status** Proposed · **Date** 2026-12-28

## Context

In [stage 1](0011-process-ownership-and-lifecycle.md#outcome), four stops
racing OCI release diverged. A revised observer and a changed fixture
passed together. In another 101 trials, killing the launcher after
`READY=1` left init waiting for OCI start. The six-second lifetime limit
eventually killed it. A long-running service must be able to outlive its
startup budget even if both the controller and launcher disappear.

The manager can own a process before it executes user code. Neither
acceptance of the handoff nor the installation of a signal handler
establishes application readiness.

## Decision under review

### Choose one winner for each invocation

Use one private, immutable decision record per Skifflet invocation. The
launcher may claim **release** only after all preflight and
[handoff checks](0011-process-ownership-and-lifecycle.md) pass. The local
stop path or deadline helper may claim **cancel**. Use the same atomic
[publish without replacement](0013-local-state-and-reconciliation.md#let-evidence-outlive-the-unit)
operation for both. Persist the winning record before acting. A stop
request's arrival time or the order of log messages cannot settle the race.

| Winning record | Permitted action | What may be reported |
| --- | --- | --- |
| Cancel | Refuse every later release. Stop the exact unit if created and verify teardown. | Pre-start cancellation only with proof that release was prevented. Keep any confirmed creation binding. |
| Release | Only the winning launcher may call `Container::start`, at most once. A subsequent stop uses ordinary bounded shutdown. | Release authorized. Execution, handled stop, signal and exit need separate evidence. |
| Missing or inconsistent evidence after a fault | Reconcile the original attempt. Withhold release on any publication error. Quarantine conflicts. | Unknown until independent evidence resolves the outcome. |

A retry may read the winner but cannot inherit permission to start.
Distinguish the caller's stop receipt from confirmed termination. Record
a stop that overlaps release even if the manager has already collected
the unit. Never release a waiting init just to let it handle SIGTERM.

### Make the manager own a separate startup deadline

Propose a transient systemd timer and a bounded one-shot check outside
the workload leaf. Record a boot-relative monotonic deadline once.
Arm and verify the timer **before** notifying the manager of handoff,
while the original unit startup timeout still applies. Refuse handoff if
arming fails. Keep timer activation independent of controller and launcher
lifetimes. Retrying a request or restarting the controller cannot extend
the deadline. Use the manager's separate stop timeout for teardown.

### Distinguish permission to release from progress past the wait

A launcher can die after claiming release but before sending start, or
after sending start and losing the reply. Checking the executable once
and then stopping the unit races a successful exec. The release claim
alone cannot settle this second race.

Evaluate a separate one-use gate between trusted init and the deadline
helper. In the pinned Youki source, [init waits for start before invoking
the executor](https://github.com/youki-dev/youki/blob/75e71b2c7e2901e8987dc63db6c075f51c13d373/crates/libcontainer/src/process/init/process.rs#L465-L505).
The [executor selection point](https://github.com/youki-dev/youki/blob/75e71b2c7e2901e8987dc63db6c075f51c13d373/crates/libcontainer/src/container/builder.rs#L258-L277)
is a candidate for this check. Keep all bundle hooks disabled.

- Before creation, allocate one boot-local gate per invocation. Evaluate
  an atomic transition from `waiting` to exactly one of `passed` or
  `expired`. Only trusted init can claim passage, after the OCI wait and
  immediately before delegating to the reviewed executor. An expired
  gate must prevent execution even if the start message arrives later.
- At expiry, reconcile identity and attempt cancellation if the release
  decision is still open. If cancellation wins, request teardown of the
  matching waiting unit. If release won, the helper must win expiry
  against init before requesting teardown. A passed gate proves progress
  beyond the wait. It disarms this deadline even on a lost reply. It
  proves neither successful exec nor application readiness.
- Recheck boot, unit, both invocation IDs, live pidfd, start time and
  cgroup before any stop. Only the manager delivers stop signals. Ignore
  late actions on a passed gate, completed attempt or different identity.
  Never reuse a unit name or recreate a missing gate for a live attempt.
  Preserve the original exit, including a failure after passage.

The gate is a proposal. Verify that it survives loss of both launcher and
controller and that no gate mapping, descriptor, writable host path or
authority survives into user code. Require a bounded manager retry on
helper failure against the same gate and original deadline. Preserve
durable outcome evidence separately. If ordering, isolation or bounded
recovery cannot be demonstrated, reject the mechanism. Record missing
evidence as unknown. Never kill a potentially running application on a
lost reply alone.

## Alternatives and consequences

A controller timeout disappears in the very failure being tested.
`RuntimeMaxSec` bounds the entire service. A permanent monitor adds a
resident process per workload. A timer adds manager objects, short-lived
work and a new failure path. If safe expiry cannot be demonstrated,
revisit the handoff protocol before expanding the workload set.

## Validation and rejection criteria

Use the [OCI regression matrix](0007-evaluation.md#regression-tests-for-the-oci-handoff)
with [fixed offline fixtures](0006-isolation.md) on one disposable
[reference guest](0010-host-compatibility.md). Predeclare startup, stop and
observation budgets. Repeat each applicable race at least 100 times.
Record the winner, actual release, markers on both streams, manager result,
elapsed time and remaining processes, units, timers and cgroups.

| Fault | Required observation |
| --- | --- |
| Cancel wins and a delayed launcher resumes | Zero user code execution. No later start or orphan. |
| Release wins and stop arrives before or after handler installation | Vary the observer independently. Distinguish a forced stop from a required handled exit. |
| Controller offline, launcher dies after transfer on either side of the release claim, before sending start | Waiting init disappears within the declared bound without a service lifetime limit. |
| Lost start reply, healthy service, immediate exits 0 and 42 | Healthy service outlives the deadline. Each short job retains its own result. |
| Gate passage races expiry, checker fails, or a stale timeout fires after replacement | Expiry prevents execution or passage prevents a timeout signal. No action affects the replacement. |
| Exec fails after passage | Preserve the failure. Never report a running or ready application from gate state. |

A stranded init, leaked gate, repeated start, lost result, wrong signal
or a required outcome left ambiguous fails the proposal. Failure to arm
the deadline must prevent release.

### Keep immediate exits behind the runtime state write

The Ubuntu package trial recorded both application markers and exit 42,
then found an empty runtime state file. The manager killed the residual
launcher during teardown. In Youki 0.9.0, start sends the notification
before saving the running state. Saving truncates the state file before
serializing it. A short job can therefore finish before that write ends.

Extend the private gate with a one-way acknowledgement. The launcher
sets it only after start returns successfully and the runtime state file
has been synchronized. Trusted init must see that acknowledgement before
attempting passage. Keep the expiry race, independent deadline and
single release attempt. A missing acknowledgement cannot authorize exec.
Preserve malformed state for investigation. Never reconstruct an exit or
delete an unverified runtime directory to make a test pass.

## Outcome

Open for review. The [stage 8 series](../../experiments/stage8/results/README.md)
matched 1,600 expected outcomes on fixed workloads. Expiry won every
contended case. Earlier passage was verified in separate cases. The trial
does not establish a hard real-time bound or application readiness.

For [Compose operations](0029-compose-project-lifecycle.md#separate-startup-order-from-runtime-dependencies),
keep dependency waits outside this timer. A project or health timeout
cannot retroactively cancel a successful release. An authorized stop must
still identify the exact running invocation.
