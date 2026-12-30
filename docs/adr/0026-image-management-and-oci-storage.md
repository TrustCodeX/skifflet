# ADR 0026 · Resolve images to verified OCI content and isolate writable roots

**Status** Proposed · **Date** 2026-12-28

## Context

The [Linux launcher](0003-runtime-boundary.md) receives a prepared bundle.
The [Mac experiment](0016-pinned-hub-image.md) verified a single reviewed
layer. A Compose project can select an image by tag, digest or platform,
request a build and recreate a service when the selected content changes.
A tag can move between planning, starting and recovering an invocation.

## Decision under review

Give the controller ownership of image selection, durable references and
admission. Use bounded, separate workers for registry access and unpacking.
Keep credentials, registry clients and build tools out of the launcher.
A prepared bundle remains a valid standalone input.

### Resolve once for each project operation

- Interpret `image`, `platform`, `pull_policy`, CLI overrides and the local
  cache together. Distinguish a missing local image, denied pull, unsupported
  platform, invalid content and unavailable builder. Honor a requested
  no-pull policy. Never substitute a stale tag after a required pull fails.
- Treat [Compose build](https://docs.docker.com/reference/compose-file/build/)
  as a separate capability. When a build is required, require an approved
  backend for the complete context, target, arguments, secrets, cache and
  platform behavior. Reject unsupported combinations before starting work.
  Feed a verified build output through the same admission path.
- Resolve an index to a matching OS, architecture and variant. Record the
  original reference, index digest when applicable, selected manifest,
  configuration, ordered layers and platform. A retry retrieves the original
  resolution. A new request may resolve a tag again. Never refetch a tag to
  reconstruct the identity of a running workload.

### Separate content, snapshots and execution

| Object | Identity and lifetime |
| --- | --- |
| Registry object | Verify descriptor digest, size and media type before publishing immutable bytes. Index tags separately. |
| Unpacked layer chain | Verify each uncompressed layer digest. Bind the ordered parent chain and unpack policy to the snapshot. |
| Container root | A container generation leases its base and owns a private writable layer or a read-only root. Stop and restart preserve that generation. Recreation allocates a fresh root. |
| OCI bundle | Bind the effective process, mounts, isolation profile and root to one invocation. Remove only its owned runtime resources after verified exit. |
| Persistent data | [Volumes and binds](0027-volumes-and-bind-mounts.md) have independent ownership. Image collection never deletes them. |

Follow the [OCI distribution protocol](https://github.com/opencontainers/distribution-spec/blob/v1.1.1/spec.md)
and [manifest descriptors](https://github.com/opencontainers/image-spec/blob/v1.1.1/manifest.md).
Use authenticated transport, repository-scoped credentials and bounded
redirects without credential forwarding. A digest checks content identity.
Admission also needs a source trust policy. Keep cache access scoped even
if physical bytes are shared.

Apply [OCI layer semantics](https://github.com/opencontainers/image-spec/blob/v1.1.1/layer.md)
in a private staging root, including whiteouts and opaque directories.
Bound compressed and expanded sizes, file counts and disk use. Refuse
escaping paths, links and unsupported special files or metadata. Prevent
partial roots from becoming visible. Merge image defaults with project
overrides for entrypoint, command, user, working directory and environment.
The controller enforces the effective policy before release.

Commit a lease before exposing a snapshot. Reconcile interrupted imports,
mounts and leases after a crash. Collect unreachable objects only after
rechecking references from stopped containers, concurrent pulls, builds
and pending operations. Quarantine inconsistent metadata. Preserve existing
roots and refuse new allocations when space is insufficient.

### Share content across projects

[Concurrent projects](0055-concurrent-compose-projects.md) may reference
one verified digest. Track references from pending plans and retained
containers independently of live processes. Refuse removal while any
reference remains. The [container storage trial](0057-container-storage.md)
would allocate private writable content per container. A tag change
cannot modify an existing container's resolved image.

## Alternatives and consequences

Docker-managed storage would require another daemon and couple cleanup to
its private layout. A complete directory copy is a simple reference backend
but can amplify disk use. Compare it with a copy-on-write backend using
the same filesystem tests. Keep the prepared-bundle path available if
image support is disabled.

## Validation and rejection criteria

Use a synthetic local registry and fixed multi-platform fixtures after
separate approval. Test cold and cached pulls, changed tags, digest pins,
missing platforms, corrupted layers, whiteouts, interrupted extraction,
concurrent imports and a full disk. Check that restart retains a private
file, recreation discards it and a mounted record survives both. Reject
credential disclosure, a changed digest on retry, cross-container writes
or collection of a referenced object.

## Outcome

Open for review. No registry, snapshot backend, builder or new workload
profile is selected for the [initial Linux engine](0020-integrated-rust-engine.md).

The [generic execution trial](0045-generic-oci-execution.md) proposes
loading a reviewed platform digest and deriving a process from its verified
image config without changing the engine for each new image.
