# ADR 0071 · Direct Docker CLI access and native policy administration

**Status** Proposed · **Date** 2026-12-31

## Context

[ADR 0070](0070-installed-docker-adapter-and-execution-policy.md) qualified
the original Docker client through an operator launcher. Running that
launcher required sudo. An administrator also had to install policy
files by hand. A terminal user needs a convenient way to run approved
applications without receiving the authority to approve them.

## Decision under review

Expose the unmodified Docker CLI on the guest PATH. Use a dedicated
Skifflet context for the explicitly selected local account. Before
installing commands or selecting a context, check for existing binaries,
links and client configuration. Refuse collisions without taking over
another engine's socket, replacing a user's configuration or changing
unrelated accounts. Keep the new installation independent of prior
profiles, their grants, identities and ledgers.

Authorize the selected account at the Docker socket using both filesystem
access and kernel peer credentials. Retain a distinct unprivileged
adapter identity. The terminal user must have no direct access to the
jobs socket, operator endpoint or policy files through the Docker grant.
Keep the original offline profile, exact matching rules and resource
limits. The grant applies to processes running as that account.

Provide native operator commands to inspect, validate, apply and revoke
execution policy. Use the same rule parser and host constraints for
validation and admission. Keep administration on the root-only native
side. Accept bounded candidate content from the CLI. Never let an API
caller choose a destination path. Validate the complete candidate before
replacing the active file. A failed validation must leave the last
accepted policy intact. Persist changes atomically with restrictive
permissions and report which policy is active.

Revocation blocks new starts and replacements while preserving inspection,
stop and removal. It does not terminate an already running application.
Keep the installed profile locked when the active document is missing or
invalid. Recheck authority at every admission boundary.

## Alternatives and consequences

An alias that invokes sudo would retain the previous privilege boundary
and could conceal which client is running. Sharing the adapter's identity
would also grant access to its native endpoint. A second policy parser
in the client could accept a document the controller would reject.
An explicit context and one validation path keep those responsibilities
separate. Supporting a single local account does not establish multi-user
isolation or full Docker API compatibility.

## Validation

Check a fresh installation in an isolated guest. Use the original Docker
CLI directly from an ordinary SSH session. Verify command lookup, context
selection, peer separation and refusal of unprivileged policy operations.
Check valid and invalid proposals, atomic replacement, readback, revocation
between create and start, and continued access to cleanup operations.

Run an HTTP application in a reviewed local Python image and a separate
Alpine reporting command over synthetic data. Check the application
response and verify retained state after container replacement. Mount
the named volume exclusively, handing it to the next job only after
removal. Demonstrate denial of an unapproved command or resource change.

Use at most two offline jobs with a read-only root, UID and GID 65532,
one CPU, 64 MiB and 32 tasks each. Limit the trial to one new volume
and loopback TCP 127.0.0.1:18080. Exclude real data, credentials, host
shares, firewall changes, reboot and release. Retire trial containers,
data and temporary grants. Verify the final rule permits only the
reviewed foreground Alpine identity command.

The [guest report](../../validation/v0330/README.md) covers a fresh
installation, direct client access, atomic policy changes and the
persistent sales application. The [operator guide](../../packaging/v0330/README.md)
documents the single-login deployment and its removal.

## Related proposal

[ADR 0072](0072-flexible-offline-execution.md) retains these exact
version 1 rules and proposes a separate policy for arbitrary commands
in verified local images with no external attachments.
