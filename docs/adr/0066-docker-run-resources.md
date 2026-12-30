# ADR 0066 · Named storage, environment and TCP publication for Docker run

**Status** Proposed · **Date** 2026-12-30

## Context

[Standalone jobs](0064-public-docker-jobs.md) can run reviewed local
content. The [terminal grant](0065-docker-interactive-terminal.md)
addresses interactive use. A small HTTP application also needs a way to
receive configuration, retain data and accept connections. Those effects
outlive an individual API request and require independent authorization.

## Decision under review

Introduce an opt-in offline standalone profile. Keep policy decisions in
the native controller. The [Docker adapter](0030-docker-engine-api.md)
translates supported fields into bounded values. Reject unknown options,
host paths, extra mounts, credentials and expanded privileges. Keep the
terminal and Compose grants independent.

* Accept explicit variable assignments under the native key allowlist and
  size limits. Preserve literal values. Never inherit the engine environment.
  Use non-sensitive configuration. Values can appear in durable job state.
* Authorize one [local named volume](0027-volumes-and-bind-mounts.md)
  at an empty /data target. Allow read-only reuse. Reject anonymous,
  external and bind sources. Pin the immutable storage identity and recheck
  it at start. Refuse overlapping writers. Preserve the volume across exit
  and ordinary container removal. Require separate operator authority and
  an exact, unused identity for cleanup.
* Accept one explicit [TCP mapping](0028-networking-and-ports.md) from
  127.0.0.1:18080 to 8080. Bind the real listener before committing a
  launch. Attach the private network before releasing the process. No
  default route, wildcard binding, UDP or automatic port allocation.
  Distinguish requested settings from an active publication. Withdraw
  forwarding by invocation when the workload exits.

Validate all requested resource types together. Keep image and command
checks, a read-only image root, per-job limits, single-start ownership
and refusal of stale IDs. A failed reservation must leave the listener
owner and stored data intact. Do not replay an uncertain start.

## Alternatives and consequences

Passing through Docker host settings would allow arbitrary mounts and
broader listeners. Encoding a Compose project for each short job would
change ownership and teardown semantics. A narrow standalone grant can
reuse the engine resource managers while limiting the commands and flags
that are compatible with Docker.

## Validation and rejection criteria

Use the original Docker CLI 29.9.3 in an isolated Debian amd64 guest.
Reuse verified offline copies of Alpine and BusyBox. Serve a synthetic
environment value from a named volume over HTTP. Verify the response,
remove the container, then verify the same bytes from a replacement.
Check read-only behavior, duplicate attachment, a real port collision,
invalid inputs, release and reuse. Check that refused requests leave
no unexpected workload or listener.

Allow at most two containers as UID and GID 65532, one CPU, 64 MiB and
32 tasks each. Keep workloads without egress. Use a private client
context and fresh state. Exclude credentials, host shares, registry
traffic, firewall changes, reboot and release. Remove only the trial
volume after verifying its identity, contents and lack of references.

## Outcome

The [Linux trial](../../validation/v0280/README.md) passed with the
original CLI. A BusyBox HTTP server returned the configured value and
Alpine read the same bytes after container removal. A real port conflict
left the object eligible for retry. The controller requires exclusive
use of the volume until container removal, including for readers.
The resource grant excludes the interactive profile. Broader port
ranges, concurrent readers and volume administration through the Docker
API remain open.
