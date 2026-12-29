# ADR 0047 · Admit public Docker Hub content under an operator policy

**Status** Proposed · **Date** 2026-12-29

## Context

[ADR 0046](0046-linux-tags-and-terminal.md) requires an operator to stage
each platform manifest, normalized tree and command vector in advance.
The [image lifecycle](0026-image-management-and-oci-storage.md) separates
resolution from execution. Can the Linux preview make that separation
useful for a previously unknown repository?

## Decision under review

Offer a separate opt-in deployment mode. A root-owned immutable policy
selects public Docker Hub repositories by exact canonical name or an
explicit wildcard. Support official and namespaced repositories. An
operator may require a platform digest instead of accepting mutable tags.
Keep the existing reviewed deployments available when this mode is absent.
Never fall back to a legacy profile to bypass the new policy.

Separate permission to import from permission to launch. Gate image
defaults, literal command replacements and the local interactive terminal
independently. An arbitrary program or image can implement a shell itself.
Disabling terminal attachment only removes PTY access. Granting arbitrary
commands or trusting arbitrary image code is a decision to allow code
execution within the workload boundary. Do not accept policy overrides
from an image or a request. Bind the policy to the deployment and check
the effective process again at launch.

Use the unprivileged registry worker for anonymous HTTPS with a repository
scope and the existing redirect restrictions. Select one Linux amd64
manifest or verify a direct manifest. Bound index, config, layers, expanded
content and file count. Verify the descriptor chain and uncompressed
layer digests. Normalize without executing image code. Seal the private
staging directory, check content and tree identity, then publish local
metadata and root together. Record the source and immutable revision.
A digest proves content identity only. Tag selection trusts the registry
and the importer. It does not establish publisher authenticity.

Runs use local state exclusively. A refresh must fail visibly on drift
and preserve the old binding. Refuse ambiguous aliases and keep a bounded
inventory. Recover local references without network access. Refuse to
remove a referenced root. Keep the existing two-workload ceiling, read-only
roots, UID/GID 65532, zero capabilities, no new privileges, private scratch,
seccomp, 64 MiB and 32 tasks per workload. No host mount, published port,
network egress or registry credentials enter an invocation.

## Alternatives and consequences

The reviewed mode gives a stronger independent baseline at higher operator
cost. Enabling a wildcard expands the trust boundary. Limit the experiment
to disposable guests and trusted local operators. Keep the existing archive
and executable restrictions. A new repository can be admissible while
its content or command is unsupported. Reject unsupported cases explicitly.
Private registries, mutable rebinding, general Compose execution and
production distribution remain outside this trial.

## Validation and rejection criteria

Use a fresh disposable Linux amd64 deployment. Resolve small public
official images without per-image admission files. Independently review
their digests before launch. Limit temporary registry access to the
importer UID, timed HTTPS destinations and established replies. Verify
firewall restoration before starting workloads. Test canonical names,
repository denial, digest requirements, invalid input, literal arguments,
image defaults, explicit shell behavior, restart recovery and cleanup.
Exercise unsupported or altered descriptors offline. Reject stale refresh
success, policy bypass, partial publications or leaked workload resources.

[ADR 0048](0048-application-profiles.md) proposes a larger application profile with explicit execution inputs.

## Outcome

Open for review. The experiment does not authorize a release.
