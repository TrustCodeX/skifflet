# ADR 0045 · Derive offline execution from immutable OCI image configuration

**Status** Proposed · **Date** 2026-12-29

## Context

The [server trial](0044-compose-services.md) selected files, arguments and
health probes in code. Adding another executable required editing the
engine. The [image lifecycle](0026-image-management-and-oci-storage.md)
calls for a verified image identity independent of a particular application.

## Decision under review

Add a generic path to the existing private Linux API, controller, image
store and CLI. Accept an explicit platform manifest digest. Keep legacy
profiles and their Compose contracts separate. Never select a generic
runtime by repository, tag, executable name or a table of known images
compiled into the engine.

### Operator authorization

A root-owned deployment policy lists reviewed Linux amd64 manifests,
sizes, expected normalized tree hashes and allowed argument replacements.
An empty argument vector selects the image defaults. The policy authorizes
inputs. It cannot supply a host path, substitute a root, inject environment
variables, grant capabilities, select a different UID or enable networking.
Bind policy identity to the deployment. Changing it requires an explicit
new deployment in this trial. No engine rebuild is required.

Use public verified blobs staged offline. Import with a separate
unprivileged worker. Check the manifest, config, all compressed layer
descriptors and ordered diff IDs. Reuse the bounded virtual filesystem
and whiteout rules from [ADR 0040](0040-reviewed-tags-layers-and-removal.md).
Check the normalized tree independently before publication. Reject
unsupported image shapes. Never extract untrusted paths through host links.

### Process construction

Read the [OCI image configuration](https://github.com/opencontainers/image-spec/blob/v1.1.1/config.md)
from the verified local image. Compose the argument vector from Entrypoint
and Cmd. An explicit command replaces Cmd and preserves Entrypoint. Resolve
the program within the verified root using image PATH or an absolute path.
Use literal environment entries and a validated working directory. Never
fall back to the host environment, host lookup or an implicit shell.

Reject unsupported user declarations, ambiguous or unsafe paths, empty
processes, unsupported root changes and unapproved commands. Derive the
OCI runtime spec under the engine's fixed isolation policy. Preserve the
resolved process and digest with the invocation so receipt replay, stop,
history and cleanup do not need a live registry or mutable tag.

### Trial boundary

Use a fresh private deployment on a disposable Linux amd64 guest. Limit
the trial to public BusyBox and Alpine images and a synthetic layered
image with literal settings. Download anonymously on the build host.
Run as UID/GID 65532, read-only root, no capabilities, no new privileges,
private namespaces, restricted syscalls, no workload network, host shares
or credentials. Keep at most two jobs, 64 MiB and 32 tasks per job.
Preserve prior state, guest firewall and boot. No package publication.

## Alternatives and consequences

Retaining an application-specific match arm would keep reviews small
but require a rebuild for every new image. Running arbitrary registry
references would mix execution semantics with trust and distribution.
This design moves trust to explicit deployment data. Operators must still
review the complete image, defaults and command choices. The resulting
evidence applies only to the supported OCI subset.

## Validation and rejection criteria

Build once. Prepare a new image after compilation and run it through
the same API, image importer and unchanged binaries. Check default and
replacement arguments, PATH, working directory, environment, identity,
exit status, logs and immutable revision. Reject malformed metadata,
tampered content and unauthorized requests. Check replay, active image
protection, cleanup and history after removal. Reject host-derived
process settings, host file access through image links, leaked units,
unbounded resources or mutation before admission.

## Outcome

Proposed. General registry discovery, arbitrary commands, Docker API
compatibility, general Compose execution and writable image roots remain
separate decisions.

[ADR 0046](0046-linux-tags-and-terminal.md) proposes a separate Linux
trial for named registry pulls and foreground terminal attachment.
