# ADR 0001 · Record architectural decisions before implementation

**Status** Accepted · **Date** 2026-12-27

## Context

Skifflet starts with a question about process supervision. An appealing process
diagram can hide a missing owner for exit status, logs or cleanup. The first
implementation would make those choices difficult to see in review.

## Decision

Write an Architecture Decision Record (ADR) in English before implementing a
choice that affects the host, isolation, ownership of state, compatibility or
the interpretation of measurements. Keep the records with the project under
the same open source license.

The initial repository contains only project documentation and licensing.
The technical records start as proposals. A maintainer must explicitly agree
to the scope and safety limits of an experiment before implementation begins.
Agreement to run an experiment leaves the architecture under test open.

| Status | Meaning |
| --- | --- |
| Proposed | The decision is open for review. |
| Accepted | A maintainer has recorded the decision and its rationale. |
| Rejected | The project declined this option and kept the reason. |
| Superseded | A later record replaces the decision. Both records link to each other. |

Keep numbers stable. Revise a proposal in place. To change an accepted decision,
write a new ADR and update the old record's status and replacement link. Record
the decision date and link the review or evidence whenever a status changes.
Update the [index](README.md) in the same change.

## Alternatives and consequences

An issue thread works well for discussion but makes the current decision hard
to reconstruct. A single design document is easy to read but couples unrelated
decisions. Small records add maintenance work. They let reviewers accept a
workload boundary while challenging the supervisor independently.

## Review

A reader should be able to identify the owner of each proposed responsibility,
the alternative considered and the observation that would change the decision.

## Related review example

The [live service catalog proposal](0008-live-service-catalog.md) illustrates
this review process. A reader can ask who declares a Dependency, who reports
an Instance and what evidence establishes that a Service offers a reachable
Interface. The example leaves the technical decision open.
