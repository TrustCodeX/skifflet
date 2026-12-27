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

## Review order

Start with the workload and isolation boundaries in 0002 and 0006. Review
the launcher, handoff and recovery together in 0003–0005. Use 0007 to
challenge the claims those records would have to support.

Use the [ADR template](template.md) for new decisions. Keep evidence and
links to superseding decisions in the relevant record.
