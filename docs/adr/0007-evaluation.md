# ADR 0007 · Verify lifecycle correctness before comparing overhead

**Status** Proposed · **Date** 2026-12-27

## Context

Removing a process from a diagram does not establish a memory saving. Shared
pages, service-manager bookkeeping, the journal and kernel resources all have
costs. A restart policy can also make a failed workload look healthy by
launching a replacement.

## Decision under review

Separate the correctness experiment from the resource comparison. Publish
the fixture definitions, environment, raw observations, failure counts and
limitations with any future result. No experiment has run yet.

### Stage 1 · Try to falsify the handoff

Use the [fixture set](0002-workload-boundary.md) under the
[isolation policy](0006-isolation.md). Record an independent host observation
of process start time, boot ID, unit, cgroup and application sequence numbers.
Correlate it with the Service key, workload ID, invocation ID and Instance ID
when present. Keep automatic restarts off and the shared catalog absent.

| Fault or transition | Required observation |
| --- | --- |
| Restart and forcibly terminate the controller | Same Service, invocation and Instance IDs with continuous output on both streams across recovery. |
| Run the exit-42 job twice deliberately | One Service, two invocations, two distinct Instances and two results. No Interface or Dependency is invented. |
| Fail before workload creation | An attempt and its failure remain visible. No Instance is reported. |
| Exit immediately with 0 or 42, including while the controller is down | Exactly one matching result with the correct code after the transient unit disappears. |
| Request a graceful stop, then test an unresponsive process | Preserve the distinction between a handled stop and a forced signal. No surviving descendants. |
| Interrupt the launcher before and after the handoff | One identified workload or a recorded failed attempt. No orphan or duplicate. |
| Lose the reply to a start request and retry | At most one workload for the invocation. |
| Trigger a memory limit or deny a required controller | Record the observed failure separately from an application exit. No unbounded fallback. |
| Interrupt cleanup or fail the result write | Retry safely or expose the missing result. Never invent success. |
| Reboot the disposable VM | Invalidate pre-boot identities. Report interrupted attempts explicitly. |

Repeat the short-job and handoff races at least 100 times per case. Report
successful and failed trials separately. Inspect the process tree and
cgroups after startup and after cleanup. Any lost required result, wrong
identity, unintended restart, output gap under controlled logging conditions,
resource leak or persistent per-container helper rejects the proposed path.
An inconclusive observation calls for better instrumentation.

Losing the association between an exit result and its Instance also rejects
the handoff. A Service name alone cannot disambiguate concurrent replicas.

### Stage 2 · Measure the whole host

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

### Separate evaluation of the catalog

Include the cost of local identity tracking in the engine baseline. Exclude
remote reporting, telemetry collection and discovery from both sides of this
comparison. [ADR 0008](0008-live-service-catalog.md#validation-and-rejection-criteria)
defines a separate, future replay of synthetic reports. Its questions about
dependency attribution, stale leases and replica eligibility require their
own evidence. Passing the local handoff tests cannot validate those claims.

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
