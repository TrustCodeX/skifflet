# ADR 0053 · Separate Compose settings, file secrets and executable health checks

**Status** Proposed · **Date** 2026-12-29

## Context

[ADR 0052](0052-compose-storage.md) exercised a billing client on a private
network with trust authentication. A web API needs to authenticate to the
database, run with a distinct identity and wait until the database can
accept connections. Including a password in a resolved environment map
would also copy it into request history and diagnostic output.

## Decision under review

Keep four decisions visible in the service plan. The CLI resolves public
settings. The engine authorizes identities, mounts and probes independently
of the CLI. Validate the whole plan before starting the first service.

| Input | Authority | What can appear in durable state |
| --- | --- | --- |
| Explicit project `.env` | CLI caller | Resolved public settings |
| File secret | Operator grant and explicit service reference | Opaque reference and mount metadata |
| Numeric `user` | Operator policy for the image and role | Approved UID and GID |
| Health check | Reviewed argument vector and timing limits | Probe definition and health state |

### Resolve only public settings

Support a bounded literal assignment file selected explicitly for the
project. Resolve required `${NAME}` references in public service environment
values. Reject missing or duplicate assignments, recursive expansion,
shell syntax and ambiguous input. Do not inherit the calling shell's
environment or interpolate paths, commands, image identities or YAML text.
Only the resolved public service values contribute to the execution plan.
This is distinct from Compose `env_file` injection. Treat the file as public.

### Grant each service one credential file

Use a synthetic password generated in the guest. Give the database a
password file for initialization and the client a separate libpq passfile.
Require password authentication over the private network. Allow only
reviewed service commands for these grants. Scope the source to an
operator-owned location outside the workload bundle and state directory.
Verify type, owner and permissions. Reject links, substitution, unknown
references and cross-service grants. Mount only the granted file under
`/run/secrets`, read-only with no execution, devices or set-ID bits.

Keep password bytes out of the CLI, API, process arguments, environment,
receipts, logs and durable engine state. The granted process can read its
file, so a malicious application could still disclose it. Restrict this
experiment to reviewed code. Retain the input across the persistence check
and retire it separately after collection. Rotation and remote secret
providers remain open.

### Run probes as the configured user

Authorize explicit numeric UID and GID pairs for each role. Reject root,
unapproved pairs and named users. Preserve the same identity, namespaces
and service resource budget for executable checks. Accept a reviewed
`CMD` vector without a shell. Bound the interval, timeout and retry count.
Discard output, collect the child on timeout and treat errors as failures.
Only a successful check for the current attempt may satisfy
`service_healthy`. Keep health transitions separate from restart policy,
as in [ADR 0051](0051-stateful-compose.md).

## Alternatives

A shared environment file simplifies setup but widens credential exposure.
A TCP handshake alone can succeed before a database is ready. Running
checks from the controller would give them a different network view and
resource budget.

## Proposed validation

Run a Rust billing API using psql and PostgreSQL 16 Alpine on the verified
Linux amd64 digest from ADR 0052. Use UID/GID pairs 65532:65532 and 70:70.
Limit each service including checks to one CPU, 256 MiB and 64 tasks.
Use a private network without egress and publish only guest loopback
port 18080. Allow HTTPS only for the unprivileged importer for up to
120 seconds and verify firewall restoration before launching workloads.

Check readiness ordering, a failed probe, rejected configuration and
credential isolation. Write and read invoices over HTTP, then check
persistence across project recreation. Inspect API responses, the ledger
and logs for the synthetic value without printing it. Audit processes,
units, mounts and network state. Limit faults and cleanup to identified
trial artifacts. Use no real credentials, shared host folders, reboot,
package update or release.

## Outcome

Open for review. This experiment covers a constrained Compose subset.

The [v0.15 report](../../validation/v0150/RESULTS.md) observed separate
credential files, a negative authentication check, a held consumer and
recovery of the same web invocation. The approved identities and command
vectors were specific to that application. [ADR 0054](0054-compose-service-policy.md)
proposes moving those decisions into operator policy and testing a
different application with unchanged binaries.
