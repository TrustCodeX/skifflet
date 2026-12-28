# ADR 0007 · Verify lifecycle correctness before comparing overhead

**Status** Proposed · **Date** 2026-12-27

## Context

Removing a process from a diagram does not establish a memory saving. Shared
pages, service-manager bookkeeping, the journal and kernel resources all have
costs. A restart policy can also make a failed workload look healthy by
launching a replacement.

## Decision under review

Use the [reference guest](0010-host-compatibility.md) and enforce
[ADR 0006](0006-isolation.md) from the first process onward. Require
[maintainer approval](0001-record-decisions-first.md) of scope and safety
before implementation. Publish fixture definitions, environment, sanitized
observations, failure counts and limitations with each result. The
[Linux process](../../experiments/stage0/results/README.md) and
[OCI handoff](../../experiments/stage1/results/README.md) reports cover
one guest. Keep the interrupted direct-stop series, revised series and
forced overlaps separate when evaluating [ADR 0011](0011-process-ownership-and-lifecycle.md#outcome).

### Advance one question at a time

Keep stages 0–5 [standalone](0014-execution-observation-and-control.md).
For each stage record the approved inputs, expected outcomes, evidence,
failures and unresolved observations. Stop on a failed or inconclusive
prerequisite. Revisit the relevant ADR before changing a failing design.

| Stage | Question and setup | Evidence required to advance |
| --- | --- | --- |
| 0 · Linux process | Can PID 1 take over a waiting process from a temporary launcher without OCI or Youki? Use a local test driver and the proposed service settings. | Prove parentage and main-process identity before release. Recover immediate exits 0 and 42 after unit collection. No resident helper. |
| 1 · OCI handoff | Repeat stage 0 with a prepared bundle and [embedded libcontainer](0003-runtime-boundary.md). | Same evidence plus the actual cgroup path, create/start ordering, launcher exit and intact journal streams. |
| 2 · Controller loss | Introduce local [state and reconciliation](0013-local-state-and-reconciliation.md). Stop and restart the controller during the numbered-output fixture. | Same process, invocation and Instance, continuous output on both streams and no repeated launch. |
| 3 · Result recovery | Lose replies, terminate the controller before exit and interrupt result import and cleanup. | Recover each expected result once after collection. Expose missing evidence and quarantine conflicts without replacement. |
| 4 · Isolation and limits | Exercise [delegation](0012-cgroup-ownership.md), denied actions, exhaustion, shutdown and reboot in the disposable guest. | Bounded teardown, enforced limits, intact neighboring unit and no stale ownership. |
| 5 · Host cost | Compare equivalent clean guests only after correctness holds. | Reproducible measurements with fixed and per-workload costs separated. Review the value of continuing. |
| 6 · Local catalog | After separate approval, project reconciled local records for jobs and replicas into a read-only inventory. | Match original identities and declaration revisions without invented endpoints, remote access or lifecycle changes. |
| 7 · Multi-host impact | After separate approval, replay synthetic reports for several hosts, callers and network paths. | Explain each caller's outcome, stale evidence and recovery after gaps. No real drain or routing change. |

### Stages 0–4 · Try to falsify the design

Use the [fixture behaviors](0002-workload-boundary.md) in both handoff
stages. For stages 0 and 1 record intent and inspect durable evidence
directly without requiring a controller database. Interrupt the launcher
before creation, while init waits, between manager acceptance and release,
and immediately after release. Follow the [ownership sequence](0011-process-ownership-and-lifecycle.md).

Record an independent host observation of process start time, host parent,
boot ID, manager invocation, unit, cgroup and application sequence numbers.
Correlate it with the Service key, workload ID, invocation ID and Instance ID
when present. Keep automatic restarts off and the shared catalog absent.

| Fault or transition | Required observation |
| --- | --- |
| Restart and forcibly terminate the controller | Same Service, invocation and Instance IDs with continuous output on both streams across recovery. |
| Run the exit-42 job twice deliberately | One Service, two invocations, two distinct Instances and two results. No Interface or Dependency is invented. |
| Fail before workload creation | An attempt and its failure remain visible. No Instance is reported. |
| Exit immediately with 0 or 42, including while the controller is down | Exactly one matching result with the correct code after the transient unit disappears. |
| Request a graceful stop, then test an unresponsive process | Preserve the distinction between a handled stop and a forced signal. No surviving descendants. |
| Interrupt the launcher before and after the handoff | One identified workload or a recorded failed attempt. Bound the wait even after manager readiness. No orphan or duplicate. |
| Lose the reply to a start request and retry | At most one workload for the invocation. |
| Trigger a memory limit or deny a required controller | Record the observed failure separately from an application exit. No unbounded fallback. |
| Deny a fixture action or exhaust the workload's PID budget | The restriction holds. The result writer still runs and the neighbor is unaffected. |
| Lock the controller database or interrupt cleanup | Keep exit evidence independently and import it once. Retry only owned cleanup. |
| Fail the result write or introduce conflicting evidence | Expose the missing result or quarantine the conflict. Never invent success. |
| Reboot the disposable VM | Invalidate pre-boot identities. Report interrupted attempts explicitly. |

Repeat the short-job and handoff races at least 100 times per case in each
applicable stage, counting exits 0 and 42 separately. Report successes
and failures for every case. Inspect the process tree and
cgroups after startup and after cleanup. Any lost required result, wrong
identity, unintended restart, output gap under controlled logging conditions,
resource leak or persistent per-container helper rejects the proposed path.
An inconclusive observation calls for better instrumentation.

Require zero lost results when storage and the manager are available.
Only a fault designed to remove evidence may expect an unknown outcome.
Losing the association between an exit result and its Instance also rejects
the handoff. A Service name alone cannot disambiguate concurrent replicas.

### Regression tests for the OCI handoff

[ADR 0021](0021-startup-cancellation-and-deadline.md) proposes a policy for
these two stage 1 findings. Keep the original series intact. For any new
trial, declare the expected winner, evidence and deadlines in advance.
Match each outcome independently of the controller.

- [Stop during startup](0011-process-ownership-and-lifecycle.md#stop-during-oci-startup) —
  Hold release until cancellation wins and prove that user code never runs,
  even after a delayed release request. Then let release win and stop before
  and after handler installation. Vary handler timing and the observer
  independently. Check the expected exit and both streams separately.
  Count a timeout as a failure when a handled stop was required.
- [Launcher loss](0011-process-ownership-and-lifecycle.md#launcher-loss-before-oci-start) —
  With the controller offline, kill the launcher after transfer and before
  release. Require bounded teardown without a whole-service lifetime cap.
  Lose the start acknowledgement in a second run and let a healthy workload
  outlive the startup deadline. Deliver a late timeout after replacement.
  Reject a stranded init, a duplicate start or a signal to either healthy
  process.

### Stage 5 · Measure the whole host

Compare against Docker Engine with its normal containerd and runc stack
on separate runs of the same clean VM configuration. Prepare identical
workload contents before timing. Match CPU and memory limits, terminal mode,
network isolation, log volume and retention. Document any unmatched
behavior, including the storage driver. Exclude pulls and image unpacking
from launch measurements.

- Measure a clean host, then an idle engine, then 1, 10 and 100 containers.
  Keep the idle engine cost visible. Alternate run order and repeat each
  configuration at least five times.
- Count resident processes by role. Sample proportional set size (PSS) from
  [procfs](https://man7.org/linux/man-pages/man5/proc_pid_smaps.5.html)
  for workloads and supervisors. Record systemd and journal deltas, cgroup
  memory and host memory separately. These views overlap and must not be summed.
- Report idle CPU over an equal 60-second window, start request to first
  application readiness event, stop request to resource release and controller
  recovery time. Publish sample counts, medians and spread for each density.
- Record kernel, runtime and engine versions, VM resources, cache state,
  journal limits and measurement tools. Publish per-run data with identifiers
  sanitized so others can reproduce the comparison.

#### Host timing and alternate VM profiles

Treat a guest CPU stall or a long clocksource readout during the test as
a failed precondition for timing. The 4-vCPU pilot logged multi-second
gaps with and without an attached SSH session. Keep these attempts outside
the measurements. The driver rejects windows outside [60, 63) seconds.
Check for scheduling gaps independently in the guest and hypervisor logs.

On this host, evaluate 2 vCPUs and then 1 if necessary, with the same
8 GiB guest, storage, journal, application and limits. Require both pilots
including 100 instances on the same profile. Keep that CPU count fixed
through all ten restores. Never pool different profiles or attribute a
guest-wide pause to an engine without independent evidence.

#### Observe exec independently of launcher exit

The first cost trial stopped while admitting job 88 in the 100-job
Skifflet window. The controller observed the launcher leave and failed
an immediate executable comparison. The original process later matched
the fixture and emitted both markers. One durable request still had no
binding. Preserve this failed trial separately.

Use the [stage 1 check](../../experiments/stage1/run.py) with a bounded
wait for the same pidfd-backed process to execute the reviewed file. Keep
the handoff and start evidence, verify the manager again and bind only
then. A timeout or dead process still fails the trial. Do not retry launch.
Test the highest density in both pilots before repeating the full plan.

#### Reference profile for Docker 26.1.5

The first reference pilots stopped before readiness. The stage 1 policy
prevented [runc 1.1.15](https://github.com/opencontainers/runc/blob/v1.1.15/libcontainer/standard_init_linux.go)
from opening the exec FIFO and then [enumerating its own file descriptors](https://github.com/opencontainers/runc/blob/v1.1.15/libcontainer/utils/utils_unix.go).
A third pilot reached the application and rejected a nonempty group list.

For this comparison only, [Docker's OCI translation](https://github.com/moby/moby/blob/v26.1.5/daemon/oci_linux.go#L206-L207)
repeats the primary GID in the group list. Require exactly that single
copy of 65532 on Docker and an empty list on Skifflet. Reject every
other group. Keep the same non-root credentials and empty capabilities.
The reference runtime needs two close-on-exec forms of `openat` without
creation, plus `fstatfs` and `getdents64` during initialization. The
fixed, static fixture must deny those operations again on **both** sides
before readiness and verify denial. A filter on flags cannot constrain
pathnames. Report this startup difference, Docker's managed mounts and
its injected hostname. These restrictions concern this trusted fixture
only and do not change [Skifflet's policy](0006-isolation.md).

### Stages 6 and 7 · Evaluate the catalog independently

Include the cost of local identity tracking in the engine baseline. Exclude
remote reporting, telemetry collection and discovery from both sides of this
comparison. Review synthetic examples independently of runtime work. For
the local projection, compare a failed creation, a job with no Interface,
two replicas and a replacement against the reconciled evidence. Disconnect
the reader and verify the same execution trace.

For a multi-host replay, cover the [catalog cases](0008-live-service-catalog.md#validation-and-rejection-criteria)
and the [consumer cases](0009-consumer-reachability-and-impact.md#validation-and-rejection-criteria).
Simulate draining B. Expect reduced redundancy for A, a blocked payment
operation for D and an unknown outcome for E. Test lease expiry, duplicate
updates, gaps and address reuse separately. Using real hosts or traffic
would require another scope and safety review.

### Evidence after stage 7

- [Stage 5](../../experiments/stage5/results/README.md) completed five
  paired rounds on the 1-vCPU profile. At 100 sleeping jobs the median
  paired reduction in additional guest memory above clean boot was 91.7%.
  This compares whole stacks. Idle CPU was inconclusive. Preserve the
  interrupted series and exclude stalled profiles from timing claims.
- [Stage 6](../../experiments/stage6/results/README.md) matched all 15
  projected snapshots. A full pipe dropped four writes. Recovery used
  a fresh view. The trial did not measure reader latency.
- [Stage 7](../../experiments/stage7/results/README.md) reproduced 92
  caller assessments from 23 synthetic scenarios. No real traffic flowed.

[ADR 0024](0024-alpha-release-criteria.md#require-evidence-at-each-milestone)
proposes stages 8–12. Keep integrated measurements separate from the
prototype baseline. Each extension requires its own scope and safety
agreement under [ADR 0001](0001-record-decisions-first.md).

### Evaluate Compose independently

Use the [compatibility matrix](0025-compose-compatibility.md#publish-a-compatibility-matrix)
to compare the same synthetic project and command sequence on clean,
separate hosts. Pin the client, Engine, image inputs and host profile.
Check observable state after each step, including failures and recovery.
Record deviations from the specification and reference client separately.

The stage 5 Docker baseline measures supervision cost only. Keep pulls,
builds, storage, forwarding and API adapter costs visible in any later
comparison. The reference Engine is never a prerequisite on the Skifflet
host.

## Alternatives and consequences

A single startup benchmark is cheaper but misses steady-state cost and
controller failures. Summing process RSS counts shared pages repeatedly.
The staged plan costs more time and can reveal that the design offers no
measurable advantage. That outcome is useful.

## Interpretation

Report fixed cost and additional cost per workload independently. Treat a
difference within run-to-run variation as inconclusive. If correctness holds
but resource use does not improve, reconsider the cost of maintaining a
custom engine. No benchmark result alone qualifies the design for production.
