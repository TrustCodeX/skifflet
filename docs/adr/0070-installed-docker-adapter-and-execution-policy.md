# ADR 0070 · Install the Docker adapter and persist execution policy

**Status** Proposed · **Date** 2026-12-30

## Context

[ADR 0069](0069-installed-controller-recovery.md) installed the controller.
Its guest trial created a temporary Docker endpoint and a one-boot grant
for two local images. A permanent endpoint makes the lifetime of that
access a design decision. An image grant alone cannot distinguish a
reviewed command from another command in the same image.

## Decision under review

Install the offline standalone adapter under systemd with its own
unprivileged identity and a private Unix socket. Give the original
Docker CLI a separate identity and a persistent, isolated context.
Check peer credentials on both hops. Keep the native job endpoint
restricted to the adapter and the operator API restricted to root.
Never replace a default context, use a shared Docker socket, accept TCP
clients or expose the engine database to either client identity.

Keep the controller responsible for admission. A root-managed, versioned
execution policy may narrow the installed profile. Require a complete
match within a single rule for the canonical reference, reviewed
manifest digest, literal argument vector and allowed resources. Include
mount mode, loopback mappings, environment, detachment, init and restart
intent. Never combine partial matches from different rules. Preserve
the offline image inventory and the host limits as independent checks.

* Install with execution denied. An explicit policy can survive a
  controller restart or guest reboot. Missing, malformed, oversized,
  unsupported or unsafely owned policy files must deny new work. Do
  not fall back to a prior grant or to the temporary activation marker.
* Recheck at creation before allocating resources, at start and before
  every replacement, including recovery after boot. Do not use a client
  flag to select a policy file. Replace the file atomically as root.
* Removing authority blocks future launches. Preserve observation, stop
  and removal of existing containers. Revocation alone does not kill a
  running application. A manual stop remains authoritative across boots.
* Use separate versioned paths and identities. Do not adopt earlier
  ledgers or change the packaged alpha. Keep interactive execution,
  registry pulls and arbitrary host mounts outside this profile.

## Alternatives and consequences

Sharing the adapter identity with a permanent client would also allow
direct calls to the native job socket. Keeping policy only in the
adapter would leave automatic recovery outside its scope. Exact rules
require operators to review command changes, including arguments that
a shell could otherwise reinterpret. They also make the decision
reproducible after a restart.

## Validation

Use the unmodified Docker CLI 29.9.3 in an isolated Linux guest. Check
that the adapter and controller start without a grant. Demonstrate a
permitted command, resource and argument mismatches, revocation between
create and start, invalid policy, denied direct access and successful
cleanup after revocation. Check the persistent context and policy on
a new boot without a temporary grant helper. Confirm stable container
and volume identity, HTTP response bytes and manual stop behavior.

Use two verified local images, at most two jobs with UID 65532, one CPU,
64 MiB and 32 tasks each, read-only roots, one synthetic named volume
and only loopback HTTP on 127.0.0.1:18080. Keep the guest offline for
workloads. Exclude personal credentials, shared folders, firewall
changes, unrelated guests and releases. Check that the guest is free
of unrelated work before an authorized reboot. Remove trial resources
and verify the selected final policy with the installed client.

The [Linux results](../../validation/v0320/README.md) cover one reboot
with the installed endpoint, a revoked start and live policy replacement.
The final [demo grant](../../packaging/v0320/demo.json) permits only
the reviewed foreground identity command.

[ADR 0071](0071-terminal-access-and-policy-administration.md) proposes
a selected terminal login and root-only CLI operations for inspecting,
validating, applying and revoking the same rule format.

## Related proposal

[ADR 0072](0072-flexible-offline-execution.md) retains these exact
version 1 rules and proposes a separate policy for arbitrary commands
in verified local images with no external attachments.
