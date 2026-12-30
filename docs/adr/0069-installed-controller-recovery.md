# ADR 0069 · Install the controller and recover standalone services

**Status** Proposed · **Date** 2026-12-30

## Context

[ADR 0068](0068-standalone-restart-and-init.md) qualified one boot
with a manual drain and a temporary systemd unit. If the controller
dies, a workload can outlive its listener. Restarting a controller,
replacing a workload and reopening a port require different evidence.

## Decision under review

Install a versioned, root-owned Linux controller unit in a dedicated
deployment with its own state directory, exclusive controller lock and
private Unix sockets. Enable it explicitly after installation checks.
Use systemd to restart a failed controller with a delay and a start
limit. Keep workload units on Restart=no. The controller remains the
only owner of replacement decisions. Leave the
[packaged alpha](0031-linux-alpha-package.md) unchanged.

Keep boot authorization for workloads separate from controller startup.
An idle installation must start without authorizing any job. Verify the
operator grant, local image revisions, volume identities and publication
rights before scheduling replacements. A manual stop takes precedence
over every automatic recovery path. Keep the existing retry bounds.

* After a controller failure, compare the current boot, invocation,
  manager identity and process evidence. Retain a healthy workload only
  when its required resources are still present. Withdraw a lost route.
  Before replacing a service that lost its listener, require verified
  ownership, termination evidence and completed cleanup. Never overlap
  two invocations of the same container.
* After a workload failure, distinguish the exit of the main process
  from a requested stop. Apply the eligible restart policy once. Record
  each new invocation and its budget consumption together.
* During normal system shutdown, coordinate service shutdown without a
  manual drain command. Preserve durable operator intent across boots.
  Restore only eligible unless-stopped services under renewed authority.
  Invalidate old process and listener identities. Follow the
  [reconciliation rules](0058-project-reconciliation.md) for unknown
  exits, missing resources and ambiguous ownership.

## Alternatives and consequences

Having systemd restart individual containers would create a second
scheduler outside admission control. Assuming that a live PID proves
availability would hide lost HTTP routes. Replaying every interrupted
command risks duplicate writes. Prefer an unavailable service that
requires review when ownership or exit evidence is insufficient.

## Validation

Use an isolated guest with the original Docker CLI, a temporary adapter
and verified local Alpine and BusyBox images. Exercise unexpected loss
of the controller and the application separately. Check HTTP response
bytes, container and volume identity, restart counts, manual stop
suppression and absence of simultaneous successors. Reboot the idle
guest hosting only trial workloads without requesting a drain manually.
This exercise does not establish recovery from sudden power loss.

Limit the experiment to two unprivileged jobs at UID 65532, each with
one CPU, 64 MiB, 32 tasks and a read-only root. Use one synthetic volume
and loopback HTTP on 127.0.0.1:18080. Exclude egress, credentials, host
shares, firewall changes and unrelated guests. Use an independent safety
guard. Remove temporary access, jobs and test data. Verify that an
enabled idle controller cannot start workloads after grant revocation.
See the [installation and removal procedure](../../packaging/v0310/README.md).

The [guest trial](../../validation/v0310/README.md) restored HTTP after
controller loss, application loss and an orderly reboot. The shutdown
unit recorded intent before the workload stopped. The test adapter was
removed and the controller remained enabled without execution authority.

[ADR 0070](0070-installed-docker-adapter-and-execution-policy.md)
adds a separate installed endpoint with distinct client and adapter
identities and a persistent operator policy.
