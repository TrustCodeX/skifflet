# ADR 0082 · Serve the private pilot through a persistent Rust gateway

**Status** Proposed · **Date** 2026-12-31

## Context

The [parallel trial](0081-independent-rust-gateway.md) compared two
healthy routes. It left the reference edge serving traffic. The next
question is whether the same Rust build can own the private listener
across service restarts and handle loss of either authenticated relay.
The single edge remains a failure domain.

## Decision under review

Use a separate systemd service for the Rust gateway. Preserve the
loopback address, application path, existing mTLS identity, authorized
peer inventory, image pin and two-probe admission gate. Use a dynamic
unprivileged user, no capabilities, restricted networking, at most half
a CPU and 128 MiB of memory. Pass credentials through the service
manager. The gateway needs neither a container socket nor workload
state. Enable it at boot after validation and restart it on failure.

Verify the prior installation and both routes before changing ownership.
Keep the previous service and its configuration intact. Quiesce only the
prior listener, start the new service, verify its identity and compare
the admitted instances, revisions, HTTP responses and metrics. Require
both replicas to qualify before disabling the previous boot entry.
Retain a local recovery path independent of the operator connection.
If qualification fails, stop the candidate, restore the previous service
and recheck the route. Record the cold admission gap separately.

Exercise one authenticated relay at a time with a bounded automatic
restart on that relay's host. Keep the application, publisher and engine
running. Verify the peer handles reads during withdrawal and that the
original instance returns through the probe gate before proceeding.
Never cause a simultaneous outage. Keep host details and captures private.
Record test traffic and counter resets in the measurement timeline.

## Alternatives and consequences

An additional proxy or a second public listener would change the data path.
A direct handoff retains the existing endpoint and incurs a short interval
without an admitted replica. A listener transfer with socket activation
would need a separate startup contract. A single process still loses its
in-memory history on restart. The old and new service counters belong to
different observation windows.

## Validation and rejection criteria

Reject a listener outside loopback, unexpected credentials, changed
workloads, a failed serving check or a second eligible peer that cannot
be recovered. Validate fixed HTTP identity, a bounded single retry, loss
of either relay, health monitoring, readmission and renewed alternation.
Require the replacement to be enabled and the previous service inactive
and disabled. Boot enablement is configuration evidence only. Exclude
reboot, host loss, publication of new routes and any release.

## Outcome

Pending review.
