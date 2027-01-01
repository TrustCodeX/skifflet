# ADR 0095 · Bind private registry reads to an operator-provisioned token

**Status** Proposed · **Date** 2027-01-01

## Context

[ADR 0093](0093-agent-delegation.md) separates the Cloud agent from
operator authority. Item 8 of the Cloud agent contract at
424b6830b575ec4dc0c60ce751a895105cc53f4e keeps registry credentials
with the engine. The existing delegated worker verifies manifests and
blobs over HTTPS but supports only anonymous reads. A repository grant
authorizes a request. It does not supply an identity to the registry.

## Decision under review

Add an explicit bearer-only mode to the dedicated offline lab controller.
Bind the mode to fresh state. Keep anonymous operation separate. Require
the operator to provision a read-only token per exact registry host and
repository path. Select it by the SHA-256 of the canonical repository
without the digest suffix. The token is opaque. The registry must enforce
its repository, expiry and pull-only permissions. Never give the engine
a push or administrative credential.

Keep the credential directory outside the policy, image store, application
mounts and agent state. Require root ownership, restrictive permissions,
bounded regular files and no links. Open only the selected credential for
a cache miss. Pass it via standard input of the private worker process
chain. No credential field in API requests or replies, arguments,
environment, ledger, image metadata or logs. The worker is part of
the trusted engine boundary. It runs under its own unprivileged UID.

Use only the configured registry over HTTPS on port 443 with hostname
verification and operator CA trust. Send the bearer header on manifest
and blob GETs only. Reject redirects and challenges without contacting
a token service or retrying anonymously. Keep the reviewed platform
digest checks and the [capacity rules](0094-delegated-capacity.md).

## Alternatives and consequences

A helper using login credentials to follow a challenge would add a
second authority and require a separate trust decision. A shared
credential file readable by the worker would expose unrelated grants.
A provisioned bearer token requires external issuance and renewal.
Atomic replacement affects subsequent downloads. An in-flight download
can still use its original token. Local hits and running sites continue
without registry access. Revoke execution rights separately. A rejected
download under inventory pressure can still cost an unused cache entry.

## Validation and rejection criteria

Use the unmodified Cloud agent, two synthetic Linux amd64 site versions
and a disposable HTTPS registry at registry.example/acme/site in an
offline guest. Require missing or invalid credentials and redirects to
fail without publishing an image. Verify the agent cannot read the
operator file. Rotate between A and B without restarting the controller,
verify authorization for manifest and blob reads, and roll back to A.
Check for credential disclosure without printing the test tokens.
Reject the design if a second destination receives credentials or if
the agent can select a different credential. No real credentials,
public network, automatic token refresh, production activation or
general registry compatibility claim.
