# ADR 0016 · Run one reviewed Docker Hub image in the Mac guest

**Status** Proposed · **Date** 2026-12-27

## Context

The [Apple silicon trial](0015-macos-linux-guest.md) uses a private
fixture built from source. A real image adds registry trust, platform
selection, archive handling and an independent application output path.
We want to exercise that boundary without giving the guest network access
or treating image metadata as operator intent.

## Decision under review

Introduce a separate opt-in command for the Docker Official Image
[hello-world](https://hub.docker.com/_/hello-world). Keep the original
smoke command offline. Resolve the Linux ARM64 v8 manifest during review.
Pin it by digest. A moving tag must never change the code admitted at
runtime. The initial manifest is
`sha256:5099b89d7666cc2186cad769ddc262ddc7c335b33f5fe79f9ffe50a01282b23e`.

1. On a cache miss the Mac retrieves the manifest, configuration and one
   layer through the [registry API](https://docs.docker.com/reference/api/registry/latest/).
   Use HTTPS, anonymous pull scope for this repository and no personal
   Docker credentials. Never forward authorization to a blob redirect.
   Bound downloads. Check each length and SHA-256 before use, including
   cached bytes. Only public content may enter the cache.
2. Deliver the verified bytes as data in the initial RAM disk. Keep the
   guest offline, with no host directory, persistent disk or registry
   credentials. Only the guest interprets the layer. Verify the
   [OCI descriptors](https://github.com/opencontainers/image-spec/blob/v1.1.1/manifest.md),
   platform, command, uncompressed layer digest and executable. Require a
   single regular file named `hello`. Never extract arbitrary paths.
3. Execute the actual `/hello` through the same Rust launcher and embedded
   Youki. Keep [the local isolation policy](0006-isolation.md), non-root
   credentials, resource budgets and pre-release checks. The operator
   supplies identity and policy. The image cannot supply hooks, mounts,
   extra arguments or a different executable.
4. Require a new invocation, a verified handoff, expected journal output
   and exit 0 from the correct manager invocation. Expose only checked
   output after collection and normal VM shutdown. A missing record or
   conflicting result fails the command. Never substitute a local fixture.

This trial does not introduce general pulls, private repositories,
arbitrary commands, layered filesystems, networking or a service catalog.
It is independent of the [amd64 cost comparison](0007-evaluation.md#stage-5--measure-the-whole-host).

## Alternatives and consequences

A Docker daemon could prepare the workload but would obscure the runtime
dependency being tested. An in-guest registry client would require a new
network and credential boundary. The fixed public manifest keeps the
review small. Each digest update requires a new review. A digest identifies
bytes and cannot establish publisher authenticity or safe execution of
unreviewed programs.

## Validation and rejection criteria

Run from an empty cache and again using verified local bytes. Check the
expected greeting, application exit, cgroup ownership, runtime deletion
and guest shutdown. Reject changed bytes, unexpected file types, platform
or command drift, extra arguments and incomplete output. Exercise the
original offline smoke path separately. Keep tokens, raw traces, image
contents and generated binaries out of the repository.

## Outcome

Open for review. The [two boots](../../experiments/macos/results/hello-world.md)
used an anonymous pull and verified cached bytes, respectively. Both
returned exit 0 and the same greeting. This evidence covers one manifest
and command. [ADR 0017](0017-macos-image-commands.md) treats other
images and operator arguments separately.
