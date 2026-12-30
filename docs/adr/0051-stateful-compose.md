# ADR 0051 · Preserve Compose data and gate startup on current health

**Status** Proposed · **Date** 2026-12-29

## Context

[OCI Compose](0050-oci-compose.md) starts verified images in dependency
order with read-only roots. An application may need a persistent database,
temporary writable files and a readiness condition before its consumers
start. [Local storage](0041-linux-storage-preview.md) and [bounded retries](0044-compose-services.md)
tested these responsibilities with fixed workloads. Applying them to
public images changes both the trust boundary and recovery behavior.

## Decision under review

Extend the offline Linux profile behind an explicit operator grant.
Revalidate normalized input at the controller. Keep one active project,
one private network, at most two services and one optional publication
on guest IPv4 loopback port 18080. Preserve the previous read-only profile.

### Give each write a lifetime

- Permit one project-scoped named local volume, mounted exclusively at
  /data on an empty target. Record immutable object identity, owner,
  device and inode. Refuse foreign objects, shared writers, binds,
  external drivers and unexpected files. Restrict execution, devices
  and set-ID bits on the mount. Never use a client-supplied host path.
- Keep the volume across replacements, controller recovery and ordinary
  down. Require explicit removal by name and expected ID after verified
  teardown. Reject removal during pending startup, execution or retry.
  Never recursively delete unrecognized volume contents.
- Allow explicit writable roots through private per-invocation copies
  with /work owned by the application. Keep the verified image immutable.
  Reject existing or redirected reserved paths. Discard private roots
  after verified termination. This trial models a retry as a replacement
  with a fresh root. [Full restart semantics](0029-compose-project-lifecycle.md)
  that retain a container's writable layer remain open.

### Observe readiness inside the service

Use a reviewed literal HTTP check against the service's own IPv4 loopback
under its namespaces, UID, seccomp and resource limits. Enforce a one-second
timeout and interval, with two consecutive failures for unhealthy status.
Reject arbitrary shell probes and unsupported timings. Report process
state, health and retry count independently. Scope observations to the
live invocation and reject stale or missing evidence. Never interpret
application log text as proof of health.

Keep service_started and add required service_healthy dependencies.
Only admit a dependent after fresh success for the exact provider.
An unhealthy but live process cannot trigger a replacement. Startup
ordering alone does not assert ongoing application reachability.

### Serialize replacement with project operations

The controller alone owns restart decisions. Support explicit no and
on-failure with one or two retries. Require a confirmed main-process
failure. Preserve the project revision, service identity, resource
limits and volume identity. Wait for collection, then reacquire the
endpoint and any listener and commit a new invocation with a durable
retry count. Discard prior health evidence. Refuse retries after a clean
exit, explicit teardown, controller loss, exhaustion or ambiguous results.
A replayed operation must never replenish the retry budget.

## Alternatives and consequences

A writable hard-linked root could corrupt every consumer of an image.
Full copies cost disk and startup time. Host-side checks would need
access to the private application network. A separate systemd retry
policy could race the controller during teardown. The bounded profile
trades general command and storage support for auditable lifetimes.

## Validation and rejection criteria

Use a fresh disposable Linux amd64 deployment with the approved Node.js
and Python Alpine platform digests. Limit registry HTTPS to the importer
UID and timed destinations for at most 120 seconds under a 2 GiB service
budget. Verify firewall restoration before application startup. Keep
UID/GID 65532, no effective capabilities, no new privileges, no external
traffic, credentials or host shares. Enforce at most one CPU, 256 MiB
and 64 tasks per service including probes.

Test a real HTTP API and file-backed SQLite with synthetic data. Verify
startup gating, failure and recovery of a live probe, bounded retries,
exhaustion and no resurrection after down. Check persistence across
down and up, isolation of /work and integrity of the image store.
Remove only the identified trial volume after validating its contents
and absence of references. Audit the ledger, mounts, helpers, processes,
guest network and listener. Reject stale health, unauthorized writes,
unexpected retries, lost committed data or leftover resources.

## Outcome

Open for review. No guest reboot, release or package update is included.

The [v0.13 report](../../validation/v0130/RESULTS.md) observed an
HTTP readiness gate and two bounded retries with a fresh working root.
[ADR 0054](0054-compose-service-policy.md) generalizes check admission.
[ADR 0058](0058-project-reconciliation.md) distinguishes retry, restart
and revision replacement for retained containers.
