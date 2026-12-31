# ADR 0080 · Move a private route to native Compose discovery

**Status** Proposed · **Date** 2026-12-31

## Context

[ADR 0079](0079-native-compose-catalog.md) validated the local API on
isolated state. [ADR 0078](0078-private-pulse-failover.md) uses an
authenticated relay and a caller-side probe. Its publisher still reads
Compose status using a project file. The installed ledger belongs to a
specific binary and policy under [ADR 0077](0077-persistent-http-pilot.md).

## Decision under review

Keep the existing relay and receiver contract. Replace each file-based
status query with a local, project-filtered native catalog read. Admit
only the configured synthetic service, slot, image digest and verified
loopback publication. Preserve the engine observation time and reject
expired, inconsistent or unavailable evidence. A healthy container is
only a candidate. The caller still requires two successful HTTP probes.
Keep unrelated services and the engine socket private. Do not fall back
to a different source on an error.

Upgrade one replica at a time. Verify the peer can serve independently
before stopping the local workload. Stop the publisher and wait for
withdrawal, then quiesce the project and controller. Retain the old
installation, publisher, source configuration and offline state together.
Start the new controller with a fresh private state directory and the same
verified offline image, policy and resource limits. Expect a new engine
identity and instance. The synthetic counter may reset. Keep independent
measurements across the change and mark gaps and resets.

After each change verify the new local catalog, HTTP identity, workload
isolation and limits. Check that the receiver admits the new instance and
alternates requests. On failure keep the route withdrawn, restore the
matching old set on that node and requalify it before continuing. Never
copy a ledger between binaries. Limit the trial to these two replicas.
Leave public routing, host networking, other workloads and the independent
balancer intact.

## Alternatives and validation

Replacing both controllers together loses the serving peer. Updating the
receiver first would couple a local source change to edge availability.
A stable report format permits a mixed-version interval. It also keeps
the scope to one previously authorized interface.

Test withdrawal and automatic readmission independently for both native
sources while sending bounded synthetic GETs. Check stale or mismatched
observations offline. Report requests, failures, coverage and the
remaining single point of failure. Do not extrapolate the results to
machine loss, a reboot or durable application data.

## Outcome

Pending review.
