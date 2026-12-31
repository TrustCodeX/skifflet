# ADR 0068 · Restart ownership, boot recovery and namespace init

**Status** Proposed · **Date** 2026-12-30

## Context

[Detached services](0067-docker-standalone-services.md) own their resources
for one invocation. A crash, a guest shutdown and an operator stop all end
a process. They express different intentions. A process running as PID 1
may also ignore TERM and force the manager to escalate.

## Decision under review

Extend the dedicated offline standalone deployment with an explicit
operator grant. Keep the default single start. The native controller
alone schedules replacement attempts. Every transient workload unit
continues to use systemd Restart=no. The Docker adapter translates
requests and observes state. It never starts a timer or chooses an image.

* Support detached jobs with the default no restart, on-failure with a
  positive limit of one or two, and unless-stopped. A confirmed clean
  termination with nonzero status can trigger on-failure. It cannot cross
  boots. Unless-stopped can also replace a successful exit. Bound automatic
  same-boot retries to two with a delay between attempts in this
  preview. Expose the cumulative restart count and the pending state.
* Keep container ID, name, explicit configuration, resource ownership and
  approved manifest stable. Each start has a distinct invocation. Recheck
  the execution grant, image revision, volume IDs and TCP reservations
  before committing a successor. Never launch over an unresolved attempt.
  Record the replacement and its budget consumption together.
* Persist a manual stop before requesting termination. It cancels a pending
  restart and survives a controller or guest restart. Preserve the
  [recovery boundary](0058-project-reconciliation.md) for uncertain
  outcomes. Qualify an orderly reboot with a private operator drain that
  suspends restarts without turning desired services into manual stops.
  Reacquire eligible resources after a changed boot and a fresh grant.
  Missing authority, ambiguous exit or cleanup evidence must block launch.
* Offer opt-in --init with the verified static [namespace init](0039-reviewed-pulls-and-namespace-init.md).
  It runs as the workload user inside the same cgroup, forwards TERM to
  its direct child, reaps children and reports the main child status.
  Keep stdout and stderr available to the application. Do not promise
  that arbitrary shell pipelines handle signals or drain descendants.

## Alternatives and consequences

Delegating restarts to each transient unit would bypass admission, reuse
an invocation and conflict with the controller's ledger. Blindly restoring
all containers after reboot would undo deliberate stops. This decision
prefers a visible blocked service when evidence is insufficient. It does
not qualify power loss, unbounded retries or arbitrary Docker policies.

## Validation

Use the original Docker CLI 29.9.3 with local verified Alpine and BusyBox
in a dedicated Linux guest. Exercise bounded failure, success, stop,
init forwarding and a real orderly reboot. Confirm boot change, stable
container and volume identity, a new invocation, HTTP availability and
manual stop suppression. Check for duplicate attempts and leftover units.

Use one new named volume, synthetic data, a read-only root and only
127.0.0.1:18080 in a private network without egress. Allow at most two
workloads, each with UID and GID 65532, one CPU, 64 MiB and 32 tasks.
Use a separate safety timer and temporary boot configuration. Exclude
host paths, credentials, registry traffic, firewall changes and release.
Retire only test resources and remove the boot configuration.

The [Linux trial](../../validation/v0300/README.md) recovered the HTTP
service once after an orderly reboot. The manually stopped peer retained
its exit status. The initial dynamic init failed inside Alpine. Install
the static binary separately when building the controller with glibc.

[ADR 0069](0069-installed-controller-recovery.md) adds automatic drain
ordering and replacement of an invocation that lost its HTTP relay
after a controller failure. It retains the manual stop and retry bounds.
