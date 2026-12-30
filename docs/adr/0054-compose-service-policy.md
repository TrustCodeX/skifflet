# ADR 0054 · Authorize Compose services through operator policy

**Status** Proposed · **Date** 2026-12-30

## Context

The [billing trial](../../validation/v0150/RESULTS.md) verified two
credential consumers. The [v0.15 profile](0053-compose-configuration.md)
recognizes their names, commands, identities and probe vectors. Renaming
the application should require a review of its grants without rebuilding
the CLI, controller or supervisor. Accepting a new file must never turn
its author into the authority for a host path, password or executable.

## Decision under review

Separate the [Compose model](0025-compose-compatibility.md) from the
operator's grants. Start with one Linux project, two services, a private
network and locally verified platform digests. Retain the existing
resource ceilings and exposure limits. Reject an unsupported field
with a service, field path and reason before provisioning anything.

### Resolve values once

The CLI resolves a bounded local project into typed data. Keep a source
map for diagnostics and omit values from errors. Use the
[Compose service model](https://github.com/compose-spec/compose-spec/blob/main/05-services.md)
as the comparison target. Initially support these explicit sources.

| Input | Proposed handling |
| --- | --- |
| Project `.env` | Select with `--env-file`. Substitute required whole-value references in public environment values only. No ambient shell fallback. |
| Service `env_file` | Resolve regular files relative to the Compose file within an approved project root. Read in declaration order. A later file replaces an earlier value. |
| Service `environment` | Explicit string values override service files, which override image defaults. Preserve an explicit empty string. Reject implicit imports and unsupported unsets. |
| External secret | Pass an authorized reference, version and target. Never substitute bytes into configuration, argv, environment, receipts, hashes or diagnostics. |

Keep the public assignment grammar bounded. Reject duplicate keys in one
file, links, escapes, recursive expansion and oversized input. Keep service
files separate from interpolation sources. A CLI caller can bypass local
parsing, so the controller validates every resulting value and field.

For example, an image sets `SITE_NAME=default` and a service file
sets `SITE_NAME=staging`. The selected .env file supplies `LABEL=demo` through
`--env-file`. An explicit `SITE_NAME: "${LABEL}"` yields `demo`.
Omitting that mapping yields `staging`. If the mapping references a missing `LABEL`, fail
resolution even when the host shell defines it. Pass `LABEL` to the
container only if the service explicitly requests it.

### Authorize the resolved execution

1. The controller derives the caller's scope from the local connection.
   Resolve the verified image configuration and effective Entrypoint and
   Cmd, preserving omitted versus cleared fields. Require a grant for the
   effective argument vector, public keys, resources and attachments.
2. Resolve `user` from an explicit numeric UID:GID or the image default.
   Resolve named users and groups only against a verified image account
   database with unambiguous entries. Require an allowed nonzero pair.
   Reject missing accounts, implicit root and ungranted supplementary
   groups. Never use the host account database.
3. Bind a secret grant to operator scope, service, image digest, effective
   process, identity and destination. Include executable probes in this
   review because they share mount access. Require a single-file read-only
   grant with restrictive ownership and mount flags. Recheck the pinned
   source at attachment. A version change requires a new plan. Existing
   containers cannot silently acquire a replacement credential.
4. Admit explicit `CMD` vectors or reviewed image checks with bounded
   intervals, timeouts, start periods and retries. An explicit disable
   cannot satisfy a healthy dependency. Keep shell checks outside this
   first profile. Run probes inside the service identity, namespaces and
   cgroup. Bound output, kill and reap on expiry and discard stale results.

Record the policy revision with the authorized plan. Deny a stale grant
before launch, including a restart. An already running application may
have read its credential. Revocation requires an explicit containment
and rotation decision. Keep controller inspection and safe shutdown
available when policy changes.

## Alternatives and consequences

Compiled profiles are easy to audit but tie every application change to
a release. Accepting arbitrary YAML commands would let an editor exfiltrate
a granted file. Versioned grants add review work. Operators can withdraw
new admissions while preserving the last known ownership records.

## Validation and rejection criteria

Use the billing project and an independent two-service fixture with
different names, commands, users and checks. Put application code in the
reviewed image. Require identical Skifflet binaries and no fixture-specific
paths in the generic execution code. Compare public value precedence with
the pinned reference. Repeat denials through the direct API, including a
changed probe capable of reading a credential, an unknown user, a replaced
file and a stale grant. Reject the design on any unauthorized start,
side effect from a refused plan, leaked synthetic value or required
application-specific code change.

## Outcome

The [Linux v0.16 preview](../../validation/v0160/README.md) exercises
a bounded subset of this proposal. The decision remains under review.

Two applications used one set of binaries with different users,
commands and health probes. The grant covers an exact normalized model
under one private operator. Live secret rotation remains outside the trial.
