# ADR 0072 · Flexible offline execution within operator limits

**Status** Proposed · **Date** 2026-12-31

## Context

[ADR 0071](0071-terminal-access-and-policy-administration.md) requires a
complete grant per command. An operator running independent calculations
in reviewed images should be able to delegate the choice of program and
arguments without also delegating access to files, networking or policy.

## Decision under review

Keep version 1 exact. Introduce a separate version 2 policy document.
Each flexible rule explicitly permits arbitrary commands, including
interpreters. This grants code execution as the workload identity. Neither
a program name nor argument filtering can prove the behavior of a script.

Select a canonical Docker Hub repository or explicitly select all repositories
permitted by the host. Optionally pin a manifest digest. Match only the
verified local inventory. The wildcard never enables downloads or expands
the host allowlist. Without a pin the operator trusts future inventory
changes in scope. Recheck the recorded revision of each job before launch.

Bound the complete argument vector by count and compact JSON bytes. Set
per-rule CPU, memory and task ceilings within host bounds. Use one complete
matching rule, in document order. Fill omitted Docker limits at create
from that rule and reject over-budget requests. Persist effective limits,
report them through inspect and enforce them through the workload cgroup.
A later policy change must never enlarge or silently resize an existing
job. Check authorization again at start and replacement.

Restrict flexible grants to foreground jobs with a read-only root, fixed
identity and no attachments, environment overrides, network, terminal,
init or restart policy. Keep administration on the private operator API.
Invalid updates preserve the previous policy. Revocation denies new starts
and leaves cleanup available. Install separately with a distinct adapter
identity, sockets, state and client context. Start locked.

## Example for review

```json
{
  "version": 2,
  "rules": [
    {
      "repository": "library/alpine",
      "command": "any",
      "max_args": 8,
      "max_argv_bytes": 256,
      "limits": {"cpu_millis": 500, "memory_mib": 48, "pids": 16}
    }
  ]
}
```

This grants an Alpine shell the same authority as a single command.
Omitting Docker resource flags requests half a CPU, 48 MiB and 16 tasks.
An explicit request for 32 MiB fits. A request for 64 MiB fails. The
executable counts toward the eight arguments. Use a full `sha256:`
manifest in an optional `digest` field to pin the selected content.

## Alternatives and consequences

Exact grants remain appropriate for repeatable services. Prefix matching
would give a misleading impression of controlling shell behavior. A
registry wildcard coupled to automatic pulls would delegate supply-chain
decisions to the caller. A different experiment must evaluate that model.

## Validation plan

Use the original Docker CLI with local Alpine and Python in an isolated
guest. Exercise repository, digest and wildcard selection, shell and
interpreter commands, explicit and inherited limits, live cgroup readback,
invalid updates, policy changes between create and start and return to
exact matching. Check that permissions from siblings cannot be combined.

Use at most two jobs with UID and GID 65532, one CPU, 64 MiB and 32 tasks
each. Exclude host mounts, volumes, ports, credentials, network access,
firewall changes, reboot and release. Revoke trial grants, retire the jobs
and verify the existing default Docker context and demo are unchanged.

## Evidence

The [Linux trial](../../validation/v0340/README.md) compares the original
Docker client view with live kernel controls. See the [operator guide](../../packaging/v0340/README.md)
for installation, policy semantics and revocation.

## Related proposal

[ADR 0073](0073-policy-controlled-hub-import.md) proposes separate
operator grants for public imports and offline execution through the
same private Docker context.
