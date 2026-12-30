# ADR 0061 · Observe one project through the Docker API

**Status** Proposed · **Date** 2026-12-30

## Context

[ADR 0060](0060-read-only-docker-inventory.md) established a single
reader and a controller-owned inventory. The original client also needs
object identity across calls, live measurements and framed log output.
Each extends the disclosure surface. Keep the [compatibility matrix](0030-docker-engine-api.md)
specific to the unmodified Linux amd64 Docker CLI 29.9.3 and
[Engine API 1.56](https://docs.docker.com/reference/api/engine/version/v1.56/).

## Decision under review

Keep the separate, opt-in adapter. Authenticate both local hops. Let
the controller select one project and derive observations from that
project's current members and resources. Never accept an arbitrary
project, host path, PID, journal selector or cgroup from a reader.
Keep operator state, systemd and the journal inaccessible to the HTTP
process. Use fresh, bounded projections. Do not forward unsupported
operations to Docker.

| Original command | Required evidence |
| --- | --- |
| docker inspect | Resolve exact names, full IDs and unambiguous prefixes. Match native identity, state, resource limits, network membership and mounts. Hide arguments, environment values, credentials and host paths. |
| docker images | Deduplicate referenced images by verified config digest. Preserve repository digests and distinguish cache contents from project membership. |
| docker logs | Bind queries to the observed invocation. Bound output, admit only reviewed fixture messages and preserve Docker non-TTY framing. Reject unsupported follow modes explicitly. |
| docker stats | Sample real cgroup v2 counters for the verified running invocation. Never carry a CPU delta across a restart or display a failed lookup as an idle container. Bound concurrent readers and end stale streams. |
| docker network ls | Return only the selected project's effective networks with consistent IDs and local scope. |
| docker volume ls | Show verified project-owned named volumes, including retained data after ordinary down. Hide host paths and unrelated volumes. |

Treat absent metadata as unknown. Distinguish client-rendered defaults
from measured values. List limitations per operation. The native
controller remains the only writer.

## Alternatives and consequences

Giving the HTTP process host privileges would expand the reader grant.
A replicated inventory could retain stale objects after teardown.
A bounded controller projection avoids a second owner but requires
explicit limits on collection time, output and stream lifetime.
Decline unobserved data rather than reuse an earlier generation.

## Validation and rejection criteria

Use fresh offline Linux state with up to two unprivileged Redis services
from the same verified local digest. Limit each to one CPU, 256 MiB and
64 tasks. Use internal networking without published ports and a new
named volume with synthetic data only. No Docker daemon, shared folders,
credentials, firewall changes or reboot. Compare original CLI output
with native state before launch, while running, after restart or
replacement, when stopped and after down. Check unsupported options,
stale identifiers, denied peers, client cancellation and cleanup.
Reject a claim on leaked data, false success or unbounded collection.

## Outcome

The [v0.23 Linux trial](../../validation/v0230/README.md) records the
client behavior, missing counters and exact limits of each operation. This decision does not
qualify mutations, a Compose client or a release.
