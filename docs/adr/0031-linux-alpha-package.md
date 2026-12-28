# ADR 0031 · Package the local alpha for two amd64 guests

**Status** Proposed · **Date** 2026-12-28

## Context

[ADR 0024](0024-alpha-release-criteria.md) defines the first developer
alpha on Debian. A second distribution needs its own compatibility
evidence under [ADR 0010](0010-host-compatibility.md). A package upgrade
could otherwise replace the only executable able to interpret a ledger.

## Decision under review

Build one amd64 Debian package on Debian 13 with the catalog enabled.
Test those exact bytes on disposable Debian 13 and Ubuntu 26.04 guests
with systemd as PID 1. Require the observed systemd series, unified
controllers, an unused fixture identity and local storage. Use
`0.1.0~alpha.1` for Debian ordering and `0.1.0-alpha.1` for the release.
Use the public beta suite only after maintainer review.

Install a root-operated CLI and a static systemd service. Keep startup
manual. Use separate private state and socket paths for this alpha.
Retain the ledger on removal. Refuse package replacement or removal
while the controller or its workloads and timers are active. Never
discard an old ledger or adopt another build's evidence automatically.

Only the existing fixed offline fixtures and synthetic impact queries
are in scope. Keep the four reader modes and startup and recovery checks
on the installed executable. Additional fixed fault cases require an
explicit qualification setting in the disposable guest. Keep raw data
private. Shut down the guests after collecting evidence.

## Alternatives and consequences

Separate builds would double the artifact matrix. A single build requires
a compatible runtime ABI on both guests. Automatic activation would
start privileged code during installation, before operator preflight.

## Validation and rejection criteria

Apply the [alpha gates](0024-alpha-release-criteria.md#decide-whether-to-tag-the-alpha)
on the same candidate. Check install, manual startup, removal, retained
state, reinstall and recovery. Record the idle and loaded process and
memory observations separately for each guest. Reject false success,
unsafe removal, an isolation failure or an unresolved required result.

## Outcome

Open for review. Distribution qualification grants no production,
arbitrary image, networking or Compose support.
