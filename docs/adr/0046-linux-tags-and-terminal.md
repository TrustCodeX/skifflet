# ADR 0046 · Resolve reviewed Docker Hub names and attach a Linux terminal

**Status** Proposed · **Date** 2026-12-29

## Context

[Digest execution](0045-generic-oci-execution.md) lets a single build run
new images using deployment data. An operator still needs to stage blobs
offline and pass an immutable reference. The [tag experiment](0040-reviewed-tags-layers-and-removal.md)
tested a fixed set of aliases. The [Mac terminal](0018-macos-interactive-shell.md)
tested a disposable guest. This trial asks how to combine those behaviors
in the Linux preview without granting workloads registry access.

## Decision under review

### Resolve names before launch

Accept explicitly admitted Docker Hub official repository names and one
tag per record, with an optional short alias. Keep the repository, tag,
platform manifest, normalized tree and allowed commands in deployment
data. Reject ambiguous bindings and caller-supplied endpoints. Resolve
an explicit pull against a public index over HTTPS, even on a warm cache.
Require one Linux amd64 descriptor matching the reviewed digest and size.
Verify all content using the generic importer. Publish a binding only after
validation. A failed refresh must leave the previous binding intact and
report failure. A run uses local state only. Persist the immutable revision
so future commands cannot redirect a receipt to different bytes.

Keep registry traffic in an unprivileged worker. Use anonymous tokens
confined to the registry, verified TLS names, bounded replies and a fixed
blob redirect allowlist. In the networked guest trial, restrict temporary
egress to the worker UID and HTTPS destinations for the reviewed registry
traffic. Use timed address entries and verify firewall restoration.
Exercise local execution after withdrawal.

### Separate console attachment from batch execution

Add foreground command syntax and a distinct interactive request. Retain
the explicit request-key interface for durable automation. Authorize an
interactive shell separately from batch command replacements. Require a
local foreground terminal. Use a private console socket and a private
devpts instance. The Linux shell receives a real controlling terminal.
Keep supervisor messages separate from terminal bytes. Forward window
sizes and control characters. Limit input to 256 KiB and output to 1 MiB.
Filter untrusted terminal controls before display. Restore local settings
on managed exits and provide an explicit abort key.

Tie the session to one foreground owner. End it on owner loss and enforce
a ten-minute ceiling independently of the CLI. There is no attach after
disconnect, shell transcript service, remote API or host shell fallback.
Check the recorded process result and collect the invocation before
reporting a normal foreground exit.

### Trial limits

Use a fresh deployment in one disposable Linux amd64 guest. Review the
official Alpine and BusyBox images. Give the interactive shell only to
Alpine. Run at most two workloads with UID/GID 65532, zero capabilities,
no new privileges, read-only root, private scratch, 64 MiB and 32 tasks
each. Keep workload network access disabled. Exclude host shares, real
data, personal credentials, persistent firewall changes, reboot and release.

## Alternatives and consequences

Resolving a tag on every run would couple availability to the registry.
A pipe would lose terminal semantics. A long-lived remote relay would
add another process and a separate trust boundary. Local-only attachment
requires the CLI and engine to share a private runtime directory and
limits the trial to trusted local operators.

## Validation and rejection criteria

Verify cold and warm pulls, tag drift refusal, cached execution, unknown
names, argument boundaries and real exit status. Verify a real terminal,
non-root identity, resize, interactive commands, interruption, logout,
owner loss and clean shutdown. Reject stale bindings used as refresh
success, data sent to unexpected destinations, workload access to the
guest network, terminal escape leakage and orphaned jobs.

## Outcome

[ADR 0047](0047-public-hub-policy.md) proposes an opt-in policy for previously unknown repositories.

Open for review. Arbitrary registry access, general tag mutation, remote
attach, general Compose execution and publication remain outside the trial.
