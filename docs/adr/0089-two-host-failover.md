# ADR 0089 · Route a static site through either of two independent guest hosts

**Status** Proposed · **Date** 2027-01-01

## Context

[ADR 0086](0086-hosted-site-boot-recovery.md) qualified a single cold
return. [ADR 0088](0088-offline-rollback.md) deliberately stopped the
previous guest before starting its replacement. Neither exercise shows
that an independent client can continue reading a site during the loss
of a guest on another machine. [ADR 0081](0081-independent-rust-gateway.md)
established the private gateway policy for a different HTTP contract.

## Decision under review

Use two concurrently serving Paçoca Live 0.15.0 amd64 guests on separate
physical machines. Deploy the same reviewed immutable image and revision
under [ADR 0083](0083-hosted-site-boundary.md). Keep distinct installations,
identities and disks. The operator owns the placement inventory and
checks each assignment before startup. Use the verified ADR 0086 engine
and its one-shot boot policy. Never share a ledger or mount application
data. There is no writer or application database in this experiment.

Run an isolated Rust gateway on a third machine. Give the laboratory
route its own explicit contract. Require fresh catalog evidence, two
successful probes, matching instance and content, and a fixed destination
for each peer. Preserve the existing private pilot defaults. A guest
relay can perform only a fixed local site read and bounded observations.
Transport requests through private host channels over authenticated SSH.
Keep all transport credentials outside the guests. Never cache a success
as a substitute for a new request.

Balance qualified replicas. Withdraw an unhealthy owner automatically.
Retry an idempotent read at most once on the other eligible replica.
Return an explicit failure when none qualifies. Readmit a recovered
guest only after new live ownership and successful probes. The fault
driver may power guests off and back on. It cannot edit gateway routes,
force eligibility or change the client destination.

## Alternatives and consequences

Two guests on one parent share its failure domain. A relay pause alone
does not exercise a lost VM or its cold return. A public load balancer
would unnecessarily expose the trial. A third, private observer isolates
the routing decision but remains a single point of failure. Shared physical
infrastructure, the observer and the transport can still fail together.

## Validation and rejection criteria

One disposable guest per host with 1 vCPU, 768 MiB RAM and 3 GiB of
disk. Preserve the existing guest disk. Initialize only the newly
created blank disk. Keep at least 3 GiB of available memory per parent
under external supervision. Each offline site runs unprivileged with
half a CPU, 64 MiB and 32 tasks. No enrollment, external guest network,
shared folders, real credentials, production traffic or host reboot.

1. Verify distinct physical placements, identical site content and
   application identity, independent engine state and two eligible routes.
2. Issue timed synthetic reads through the same listener before, during
   and after each cut. Record status, body, actual responder, latency,
   retries, eligibility and failures. Require both responders initially.
3. Cut virtual power to one guest without shutdown hooks. Confirm it is
   off. Require removal within 15 seconds of confirmed loss and at least
   30 consecutive successful survivor reads over 30 seconds with the
   original survivor instance. Count failures during detection too.
4. Restart the guest on its original disk. Require a changed boot,
   invocation and instance, preserved installation and deployment, and
   automatic readmission within 120 seconds. Verify both hosts serve
   again before repeating in the opposite direction.
5. Reject a missing transition, wrong response, observation gap, duplicate
   owner, manual routing intervention or unaccounted request. Keep raw
   evidence private. Shut down both guests and restore the original media.

This is a read-only failover experiment. The [joint acceptance
contract](../../validation/hosted-site/acceptance.md) separately requires
physical parent loss, independent ingress, writer fencing and durable
transaction evidence. A successful guest cut cannot close those gates.
