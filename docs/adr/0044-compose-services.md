# ADR 0044 · Gate Nginx on Redis health and bound failure retries

**Status** Proposed · **Date** 2026-12-29

## Context

The [counter](0043-compose-counter.md) reported readiness from the application
itself. A long-running server can be alive while unable to answer a request.
[Project lifecycle](0029-compose-project-lifecycle.md) requires evidence from
the current invocation and a single owner for restart decisions.

## Decision under review

Admit a second, reviewed Linux amd64 Compose project. Use official Alpine-based
Nginx and Redis images pinned by platform manifest digest. Fetch public
content on the build host and recheck the manifest, config, layers and
selected runtime files in an unprivileged offline importer. Run the real
server executables under a fixed init with explicit arguments. Exclude
image entrypoint scripts, builds, modules and arbitrary commands.

- Allow only named synthetic environment values. Bind them to the effective
  model and process configuration. Never interpolate from the operator's
  shell, read an env file or copy registry credentials into a bundle.
- Check Redis PING and a local Nginx HTTP response inside their respective
  namespaces and resource limits. Bound probe time and frequency. Require
  fresh successful evidence for the right invocation before satisfying
  `service_healthy`. Show health separately from process state in ps.
  A failed probe alone cannot trigger a restart.
- Use `restart: "no"` on Redis and `restart: "on-failure:2"` on Nginx.
  Only the controller can replace a failed invocation. Persist the retry
  count and wait for cleanup before admitting another attempt. Reacquire
  the loopback listener, invalidate old health and bound the wait. Never
  retry an explicit down, a clean exit, an uncertain result or a controller
  interruption. Do not infer a runtime traffic dependency from startup order.
- Keep a fresh private deployment in one disposable VM, two concurrent
  unprivileged services at most, 64 MiB and 32 tasks each including probes,
  read-only roots with bounded private scratch as needed, no capabilities,
  no egress, no host shares and no guest publication beyond 127.0.0.1:18080.
  Redis holds synthetic data in memory. Keep the counter's volume separate.
  No firewall changes, real data, credentials, reboot or package publication.

## Alternatives and consequences

Systemd restart directives would compete with the controller's ledger.
Probing from the host would require exposing Redis or crossing a namespace
boundary. A fixed init adds a process per service inside the workload
budget. A reviewed runtime subset keeps import bounded and requires a new
review when the image or server arguments change.

## Validation and rejection criteria

Check a changed environment, invalid policy and inconsistent health
declaration before launch. Observe Redis health before Nginx, verify a
real HTTP response and the child environments, and check that a repeated
up preserves identities. Interrupt only owned test processes. Distinguish
an unhealthy but live server from a failed process. Verify two replacements
with new health evidence, exhaustion, no retry for Redis and no resurrection
after down. Reject duplicate services, stale success, external publication,
leftover jobs or any change to guest network state.

## Outcome

Open for review. This experiment covers a bounded subset of Compose.
It leaves general image compatibility, arbitrary health commands, restart
across guest reboot, unlimited retries and production use open.
