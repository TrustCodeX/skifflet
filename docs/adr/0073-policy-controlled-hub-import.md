# ADR 0073 · Policy-controlled Docker Hub imports for flexible jobs

**Status** Proposed · **Date** 2026-12-31

## Context

[ADR 0064](0064-public-docker-jobs.md) separated public image import from
execution using a temporary operator marker. [ADR 0072](0072-flexible-offline-execution.md)
allows arbitrary commands against a preloaded local inventory. Operators
need a way to populate that inventory from the original Docker CLI while
retaining control over both the sources and the code that can run.

## Decision under review

Use the same private client context for two mutually exclusive phases in
a separate preview installation. Keep the controller responsible for both
decisions. The adapter can request a reference and poll a ticket. It cannot
select the worker, policy location, phase or network destinations.

1. During import, require a root-managed import grant and an empty job
   list. Deny creation, starts and recovery. Permit only public Docker Hub
   repositories accepted by the host profile and a complete import rule.
   Support canonical repository names and an explicit wildcard. Make tag
   resolution an explicit choice. A digest pin requires that exact platform
   digest in the request. A tag is never proof of a pin.
2. Close import admission, drain the worker and restore the network boundary.
   Check the selected Linux amd64 manifest digests independently. Start
   the offline profile locked. Switching phases is an operator action.
3. Apply a separate exact or flexible execution grant to verified local
   inventory. Keep the existing host restrictions and admission checks
   on create and start. A missing local image must not cause an implicit
   network fetch, including when the Docker CLI retries with a pull.

### Import rules

Use a distinct document shape for imports. For example, an operator could
allow tags and digests for one repository and require a platform digest
for a second repository.

```json
{
  "version": 3,
  "rules": [
    {"repository": "library/alpine", "allow_tags": true},
    {"repository": "library/busybox", "allow_tags": false}
  ]
}
```

Allow an optional `digest` field only with `allow_tags` set to false.
Allow 1–32 rules. Reject mixed execution and import documents, unknown
fields, malformed names and invalid pins. Apply the same bounded read,
validation, atomic replacement and revocation guarantees as
[ADR 0071](0071-terminal-access-and-policy-administration.md). A missing
or invalid grant denies new imports. Never infer a download permission
from an execution wildcard or grant execution on successful download.

Reuse the bounded unprivileged worker and the immutable local bindings.
Verify the platform selection, manifest, configuration, compressed layers,
unpacked contents and normalized root before publishing. Keep repository
identity in every lookup. Reject a changed binding. Never accept personal
credentials, registry overrides, client-provided URLs or host paths.
Do not promise to run every image format, image size or entrypoint.

## Alternatives and consequences

Automatic download on a miss is convenient but would permit a client
to initiate network traffic during an offline phase. Sharing a wildcard
between phases would let someone who can run local programs expand the
trusted inventory. Requiring an operator transition costs an extra step
and keeps inventory review independent of program selection.

## Validation plan

Use a fresh inventory and the original Docker CLI. Exercise tag and
platform-digest pulls, repository and pin denials, invalid updates,
phase separation, revocation and a missing-image retry. Compare the
returned digests with independent selections. Run distinct custom
commands in Alpine and BusyBox after restoring the firewall. Verify
resource refusal, effective limits and cleanup.

Limit importer HTTPS to the importer identity and reviewed Hub endpoints
for at most 120 seconds with automatic expiry. Exclude guest DNS, personal
credentials and persistent firewall edits. Keep the two offline jobs
within one CPU, 64 MiB and 32 tasks each, UID and GID 65532, read-only
roots and no mounts or published ports. No reboot or release. Verify
the original default context and its policy, remove test jobs and
revoke both trial grants.

## Evidence

The [Linux trial](../../validation/v0350/README.md) exercised the original
Docker client with a fresh store and two independent policy phases.
The [guide](../../packaging/v0350/README.md) describes operator actions
and the explicit network boundary.

## Related proposal

[ADR 0074](0074-automatic-pull-on-miss.md) proposes an opt-in profile
for automatic download on an authorized miss when the operator has
already reviewed the platform digest.
