# ADR 0074 · Automatic pull on an authorized Docker run miss

**Status** Proposed · **Date** 2026-12-31

## Context

[ADR 0073](0073-policy-controlled-hub-import.md) separates import and
execution into two controller phases. This gives operators a review point
after download, but requires an operator transition before the first run.
For pre-reviewed platform revisions the decision can move before download.

## Decision under review

Add an opt-in profile with its own controller, state, adapter identity
and Docker context. Keep the earlier offline and import-only profiles
separate. Default to locked. An ordinary Docker client must be able to
run a missing image without a wrapper, explicit pull or service switch.

Use a version 4 operator document with independent source and execution
permissions. An import entry binds one canonical Docker Hub source to
one expected Linux amd64 manifest digest. For a digest reference these
must agree. Reject ambiguous bindings. Execution rules retain the flexible
command and resource bounds of [ADR 0072](0072-flexible-offline-execution.md).
An execution wildcard cannot add sources to the import list. Import
permission alone cannot run code. Replacing or revoking a policy must
not silently turn a pending miss into broader authority.

### Example for review

```json
{
  "version": 4,
  "imports": [
    {
      "image": "library/alpine:3.22",
      "digest": "sha256:9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63"
    }
  ],
  "rules": [
    {
      "repository": "library/alpine",
      "digest": "sha256:9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63",
      "command": "any",
      "max_args": 8,
      "max_argv_bytes": 256,
      "limits": {"cpu_millis": 500, "memory_mib": 48, "pids": 16}
    }
  ]
}
```

### Admission sequence

1. On create, validate the host profile, canonical source, name, object
   capacity, command, resource request and expected revision. Reject
   unauthorized requests before contacting a registry or allocating a
   job. A verified cache hit needs no registry refresh.
2. On an eligible miss, return a missing-image response. Let the original
   client decide whether to request a pull. Returning a miss alone must
   not start a download. Preserve the no-download behavior of
   `--pull=never`. An automatic pull requires a bounded, expiring
   correlation with the authorized miss and the same source. A direct
   pull without that correlation has no authority in this profile.
3. Use the existing unprivileged, single-worker importer. Recheck grants
   on the pull request, polling and before publication. Validate the
   selected manifest against the reviewed pin before publishing a local
   binding. A changed tag, failed verification or revoked grant must not
   publish an unauthorized image or create an object. Do not trust client
   credentials, host paths, registry overrides or alternate platforms.
4. The client retries create. Check the actual revision and the complete
   execution rule again on create and start. Keep the saved limits fixed.
   Do not give workloads the network access of the downloader. Preserve
   inspection, stop and removal after revocation.

The server sees API operations, not a trusted CLI command line. A client
can reproduce the request sequence directly. The operator grants authority
to the selected local account within the policy bounds. Correlation is
not a substitute for checking both grants.

## Alternatives and consequences

Fetching inside the create handler would bypass the client's pull choice.
Allowing arbitrary tag resolution would move a trust decision after code
has been selected. Requiring reviewed pins limits convenience when tags
move. The explicit two-phase workflow remains available for discovery
and review of unknown revisions.

## Validation plan

Use a fresh store and the original Docker CLI with reviewed Alpine and
BusyBox images. Check missing tag and digest references, cache reuse
after closing registry access, denied commands or resources, missing or
revoked permissions, unexpected digests, expiry and cleanup. Verify that
the user needs no manual transition between download and start.

During the trial restrict HTTPS to the importer identity and reviewed
Docker Hub destinations for at most 120 seconds with automatic expiry.
Exclude guest DNS and personal credentials. Verify firewall restoration.
Allow at most two workloads with UID and GID 65532, no egress, read-only
roots, one CPU, 64 MiB and 32 tasks each, no volumes or published ports.
Preserve the default context and previous profiles. Revoke trial grants
and retire test jobs. Exclude reboot, merge and release.

## Evidence

The [Linux trial](../../validation/v0360/README.md) records cold tag and
digest runs, cached execution after firewall restoration and the negative
cases. The [operator guide](../../packaging/v0360/README.md) covers the
separate opt-in deployment and the two decisions in version 4 policy.
