# ADR 0064 · Public Docker Hub jobs with custom arguments

**Status** Proposed · **Date** 2026-12-30

## Context

[ADR 0063](0063-docker-pull-create-run.md) tested one platform digest
and five command vectors. The Docker client should also work with a
repository that was unknown when the adapter was built. An operator
who grants this ability is allowing code execution. An image can run
a shell even if the caller cannot override its command.

## Decision under review

Use a separate, opt-in standalone deployment. Keep the fixed-image
grant available. Reuse the native [Hub policy](0047-public-hub-policy.md)
for official and namespaced public repositories, optional digest
requirements and literal argv replacement. Only a root-owned policy
may grant a wildcard. Accept no credentials or client policy overrides.
Keep private registries, arbitrary Docker options and PTYs out of scope.

Separate two phases. During import the Docker client can request a tag
or platform digest. The native worker verifies and publishes the linux/amd64
content. Resolve names within a repository. Reject drift or ambiguity.
During execution the operator closes registry access and enables local
starts only after checking the selected digests. Never initiate a download
on a missing image in this phase. Bind create to the immutable revision,
then recheck the policy, content and process at start. Preserve the
one-attempt contract even after a lost reply.

Pass arguments literally. Only an explicit shell or image entrypoint can
interpret them. Capture bounded stdout and stderr separately by invocation.
Return non-TTY Docker frames after exit and report the actual exit status.
Keep launcher diagnostics out of the data streams. Enforce a workload
deadline independently of client polling.

## Alternatives and consequences

Translating each new image into a compiled command table would require
another build for every application. Forwarding arbitrary Docker create
fields would grant unrelated host access. A bounded public importer still
rejects unsupported platforms, archives, executables and image settings.
A digest identifies content without authenticating the publisher. The
operator must trust the local client and review the workload.

## Validation and rejection criteria

Use the original Linux Docker CLI 29.9.3 without a daemon and a private
temporary context. Pull official Alpine and BusyBox images through an
unprivileged worker. Limit HTTPS to that identity and registry destinations
for at most 120 seconds with no guest DNS. Check firewall restoration
before executing. Limit the trial to two offline containers with read-only
roots, UID 65532, one CPU, 64 MiB and 32 tasks each. Use synthetic inputs,
no host mounts, published ports or credentials.

Verify argument boundaries, shell selection, separate streams, nonzero
exit, identity and cleanup. Reject unauthorized repositories, malformed
references, extra privileges, download after activation and cross-object
output. Record unsupported behavior explicitly.

## Outcome

The [Linux trial](../../validation/v0260/README.md) exercised tag and
platform digest imports with the original client. It verified grant
revocation between create and start, byte limits, independent stderr,
exit status and timeout. The tested profile permits up to 4 KiB per
channel and a 12-second service runtime. The operator approves each
canonical source and resolved digest together. General Docker Engine
and Compose compatibility remain open. [ADR 0065](0065-docker-interactive-terminal.md)
introduces a separate offline terminal grant.

## Related proposal

[ADR 0073](0073-policy-controlled-hub-import.md) proposes separate
operator grants for public imports and offline execution through the
same private Docker context.
