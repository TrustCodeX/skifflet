# Architecture decisions

[Skifflet](../../README.md) uses Architecture Decision Records (ADRs) to make
design choices reviewable before implementation. Each proposal states what
would change the decision. The first record establishes the process.

| ADR | Question | Status |
| --- | --- | --- |
| [0001](0001-record-decisions-first.md) | How do we make and revise decisions? | Accepted |
| [0002](0002-workload-boundary.md) | Which workloads and hosts belong in the first experiment? | Proposed |
| [0003](0003-runtime-boundary.md) | Where should Rust call Youki's libcontainer? | Proposed |
| [0004](0004-supervision.md) | Can systemd replace a resident shim and preserve exit status? | Proposed |
| [0005](0005-recovery.md) | What can the engine recover after a crash? | Proposed |
| [0006](0006-isolation.md) | What must be isolated before a workload can run? | Proposed |
| [0007](0007-evaluation.md) | Which failures rule out the design, and how should we measure cost? | Proposed |
| [0008](0008-live-service-catalog.md) | How can a live service catalog correlate contracts, running instances and observed calls across hosts? | Proposed |
| [0009](0009-consumer-reachability-and-impact.md) | Which callers can reach a service, and which operations would a change affect? | Proposed |
| [0010](0010-host-compatibility.md) | Which guest and host capabilities must we verify before a trial? | Proposed |
| [0011](0011-process-ownership-and-lifecycle.md) | Who owns the process at each step from start request to exit? | Proposed |
| [0012](0012-cgroup-ownership.md) | Who may change the cgroup hierarchy and how do we preserve capacity for teardown? | Proposed |
| [0013](0013-local-state-and-reconciliation.md) | How do we reconcile local intent, creation and exit evidence after a crash? | Proposed |
| [0014](0014-execution-observation-and-control.md) | How can we observe a host without gaining authority over its workloads? | Proposed |
| [0015](0015-macos-linux-guest.md) | Can a Mac run the Linux trial in one disposable ARM64 guest? | Proposed |
| [0016](0016-pinned-hub-image.md) | Can the offline Mac guest run a reviewed Docker Hub image? | Proposed |
| [0017](0017-macos-image-commands.md) | Can Alpine and BusyBox run operator commands in the offline Mac guest? | Proposed |
| [0018](0018-macos-interactive-shell.md) | Can a local terminal control an Alpine shell inside the disposable Mac guest? | Proposed |
| [0019](0019-macos-alpine-egress.md) | Can the disposable Alpine shell install curl through a restricted HTTPS gateway? | Proposed |

## Stage 1 findings

The [OCI trials](../../experiments/stage1/results/README.md) exposed two
gaps in startup supervision. ADR 0011 records what happens when
[stop races startup](0011-process-ownership-and-lifecycle.md#stop-during-oci-startup)
and when [the launcher dies before OCI start](0011-process-ownership-and-lifecycle.md#launcher-loss-before-oci-start).
Both policies remain open. [ADR 0007](0007-evaluation.md#regression-tests-for-the-oci-handoff)
lists the regression tests.

## Review order

1. Read the [service model](0008-live-service-catalog.md#service-model) for
   the meaning of Service, Instance, Interface and Dependency. These concepts
   apply on the first host even when no shared catalog is available.
2. Check the workload, isolation and host assumptions in 0002, 0006 and 0010.
3. Read 0003–0005 alongside the proposed ownership sequence in 0011,
   delegation in 0012 and local state in 0013. Use the
   [evaluation stages](0007-evaluation.md#advance-one-question-at-a-time)
   to identify the first observation that would rule out the design.
4. Review the [limits of observation](0014-execution-observation-and-control.md).
   Return to [ADR 0008](0008-live-service-catalog.md) for the optional
   multi-host view. Review its evidence rules separately from the local tests.
5. Walk through the [drain example in ADR 0009](0009-consumer-reachability-and-impact.md#worked-example).
   Check which callers retain a path, which lose their last path and where
   the evidence is incomplete.

Use the [ADR template](template.md) for new decisions. Keep evidence and
links to superseding decisions in the relevant record.
