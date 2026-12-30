# ADR 0067 · Configurable resources and long-lived standalone services

**Status** Proposed · **Date** 2026-12-30

## Context

[ADR 0066](0066-docker-run-resources.md) qualified a single mapping,
volume and configuration key for a short job. A service may need to
serve two interfaces, read assets separately from writable state and
stay up until its owner stops it. A partially reserved set of resources
can also block an unrelated launch.

## Decision under review

Extend the private [Docker adapter](0030-docker-engine-api.md) and native
job protocol. Keep policy, identity checks, resource allocation and stop
ownership in the controller.

* Use a bounded set of independently authorized named mounts, explicit
  environment assignments and IPv4 loopback TCP mappings. Reject duplicate
  sources, targets, keys and host ports. Check the entire request before
  provisioning. Keep the old single-volume profile available. Never accept
  a host path through the named-volume interface.
* Pin each volume by immutable ID. Recheck its source and mount point at
  start. Retain exclusive references through exit until container removal.
  Preserve each volume independently of its container. Require a separate
  operator request with the exact ID to remove an unused empty volume.
* Reserve all listeners before committing the invocation. If one bind
  fails, release every socket from that attempt and leave the object
  eligible for retry. Expose requested mappings separately from active
  forwarding. Withdraw all listeners on termination.
* Require a separate service grant for detached, non-interactive jobs
  without a runtime deadline. Retain startup and shutdown deadlines,
  output bounds, cgroup controls and the existing foreground lifetime.
  Route Docker stop through the native lifecycle for the original
  invocation. Wait for a confirmed result and cleanup. A client timeout
  must not determine service lifetime. Keep one start per object.

## Alternatives and consequences

Raising the batch timeout delays the same failure. Inferring service
authority from a port would prevent offline workers and extend the life
of short HTTP tests unexpectedly. A separate operator grant makes the
resource cost explicit. Detached applications can retain their entire
allocation until stopped. File size limits do not impose a filesystem
quota. Use trusted images and synthetic configuration only.

## Validation boundaries

Use the unmodified Docker CLI 29.9.3, verified local BusyBox and Alpine
images and a fresh private deployment in one Linux guest. Exercise two
volumes at /data and /assets, several allowlisted keys and two mappings
from 127.0.0.1 ports 18080 and 18081 to 8080 and 8081. Verify distinct HTTP
responses, read-only enforcement, data after removal, partial reservation
rollback, service availability past the batch deadline, explicit stop,
listener reuse and exact cleanup. Reject the experiment if a refused
request starts a process, acquires an unauthorized mount or leaves a
listener behind.

Allow at most two workloads, each with UID and GID 65532, one CPU, 64 MiB
and 32 tasks. Keep read-only image roots and private networking without
egress. Bound the trial externally to ten minutes. Exclude host shares,
credentials, firewall changes, host reboot, release and automatic merge.

## Outcome

The [Linux service trial](../../validation/v0290/README.md) verified two
simultaneous HTTP mappings, independent volume permissions, an 80-second
Docker wait and a successful retry after a partial bind conflict. A worker
that handled TERM exited with status 0. The HTTP pipeline required forced
termination and returned 137. This decision leaves automatic restart,
arbitrary signal selection and configurable stop grace periods open.
