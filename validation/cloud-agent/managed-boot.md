# Managed boot preview

Use only in a separately approved, isolated guest with a fresh state
directory, exactly one dedicated controller and a validated delegation.
This profile changes the persistent binding. Never change an existing
once installation in place or run both drain implementations.

In the rendered controller unit change the boot mode from once to
managed before first launch. Preserve the exact VM and filesystem
identifiers and all other checks in [node installation](node-install.md).
Install managed-drain.service as skifflet-v0380-drain.service under
/etc/systemd/system and enable it for multi-user.target. Require it to be
active before any up. Check the Before relationship on every transient
workload. On system shutdown the drain waits for the controller to record
the running owners and stop accepting commands. Failure to obtain an
acknowledgment within 15 seconds invalidates the clean-shutdown test.

## Agent behavior

Poll ps per project. Both mutations return conflict with code recovering
during a cold start. Wait for running, or report recovery_hold and its
reason_code. Keep the previous normalized model to release a hold with
down and a new request key. Wait for down before publishing under a
new name. pending is only acceptance. An unverified absence must not
free capacity. A held row stays in the catalog even if items is empty.
A conflict may also report operation_in_progress, capacity_exhausted,
revision_mismatch, stale_request or state_conflict. A denied response
requires correcting the request or its authorization.

A non-zero observed main exit after running counts once. Below three
consecutive failures a failed service may retry at the next host boot.
Failure during recovery itself holds immediately. A boot change alone
never increments the counter. Five minutes of continuous running with
the private route intact clears the streak. This measures controller
readiness, not an application-level HTTP probe.

## Qualification boundary

Run the pure SQLite cases on a compatible Linux builder with
`cargo test --locked -p skifflet-engine --features cloud-lab managed::tests`.
These cases exercise transactions with synthetic boot IDs and absent-unit
observations. They cannot prove guest shutdown order, resource cleanup
or successful listener rebinding. Before deployment, follow ADR 0096
with two projects and distinct ports. Record the boot IDs and exact
HTTP bodies before and after two normal reboots and three short power
interruptions. Stop the agent and registry before recovery. Also exercise
an old receipt, a held down with a still-live unit, an interrupted
transfer, corrupted cache, a manual stop, a timeout and an identity
mismatch. Check one live owner per project and no leaked reservations.
