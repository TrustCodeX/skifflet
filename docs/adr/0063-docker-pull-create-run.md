# ADR 0063 · Pull, create and run with an explicit Docker grant

**Status** Proposed · **Date** 2026-12-30

## Context

[ADR 0062](0062-docker-container-lifecycle.md) limits control to existing
project members. The original Docker CLI also coordinates image import,
container creation, attachment, start and wait. Each step has different
effects. A successful create must leave a durable, unstarted object.
[ADR 0030](0030-docker-engine-api.md) requires independent evidence for
each operation and prohibits replaying an ambiguous start.

## Decision under review

Use a dedicated local grant for standalone containers. Preserve the
existing reader and project lifecycle grants. Authenticate the Unix
peer at each boundary. Keep registry resolution, durable state and
execution under the native controller. The HTTP adapter must not read
the database, invoke a process supervisor or forward requests to Docker.

Separate import and execution authority. Accept an exact approved
public Docker Hub platform digest and no registry credentials. Reuse
[the native importer](0047-public-hub-policy.md) and report completion
only after verified publication. Refuse unsupported request fields,
privileged settings, host paths, custom networking and unreviewed argv
before creating anything. Limit request sizes, waits and output.

Reserve a unique name and ID at create. Do not launch until start.
Record the invocation before reporting completion. Tie attach and wait
to that object. Preserve non-TTY stream framing and real process exit
status for foreground run. Support detached execution separately. Keep
uncertain outcomes observable. Never retry a start after losing a reply.

## Alternatives and consequences

Treating create as run would break clients that prepare a container
before starting it. Giving the Docker process native operator access
would bypass the scoped policy. A restricted profile leaves many Docker
options unavailable. Report tested options and refusal cases explicitly.

## Validation and rejection criteria

Use the original Linux amd64 Docker CLI 29.9.3 without a daemon, personal
configuration or shared directories. Test a real public BusyBox pull
by digest, with a temporary importer-only HTTPS window of at most
120 seconds and no guest DNS. Confirm firewall restoration before
execution. Use isolated state and at most two offline, unprivileged
containers with read-only roots, one CPU, 64 MiB and 32 tasks each.
Use reviewed commands, bounded synthetic output, no ports or volumes.
Verify create without a process, name collisions, run output and exit,
denied inputs and cleanup. Reject implicit fallback, a fabricated pull,
unexpected execution, duplicate launches or elevated access.

## Outcome

The [v0.25 Linux trial](../../validation/v0250/README.md) reports the
exact client profile, image, grants and observed results. The read-only
standalone importer represents verified final-layer aliases as relative
links. The ordinary application importer keeps its copy accounting. No release or
general Compose client qualification follows from this experiment.
[ADR 0064](0064-public-docker-jobs.md) proposes a distinct opt-in
profile for public references and custom commands.
