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

## Review order

1. Read the [service model](0008-live-service-catalog.md#service-model) for
   the meaning of Service, Instance, Interface and Dependency. These concepts
   apply on the first host even when no shared catalog is available.
2. Check the workload and isolation boundaries in 0002 and 0006. Review the
   launcher, handoff and recovery together in 0003–0005. Use 0007 to challenge
   the proposed single-host design.
3. Return to [ADR 0008](0008-live-service-catalog.md) for the optional
   multi-host view. Review its evidence rules separately from the local tests.
4. Walk through the [drain example in ADR 0009](0009-consumer-reachability-and-impact.md#worked-example).
   Check which callers retain a path, which lose their last path and where
   the evidence is incomplete.

Use the [ADR template](template.md) for new decisions. Keep evidence and
links to superseding decisions in the relevant record.
