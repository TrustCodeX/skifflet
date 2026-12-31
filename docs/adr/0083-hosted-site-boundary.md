# ADR 0083 · Isolate a hosted site in a dedicated guest

**Status** Proposed · **Date** 2026-12-31

## Context

A generated site contains untrusted input. The first paid product needs a
published revision, durable requests, notification and verified domains.
[Local concurrency](0055-concurrent-compose-projects.md) lacks tenant
authorization. [Filesystem experiments](0057-container-storage.md) did not
enforce live block quotas. The private gateway handles a synthetic contract.

## Decision under review

Limit the first candidate to immutable static assets served by a reviewed,
platform-built non-root executable. Treat archives, HTML and browser scripts
as untrusted. Build and validate assets outside serving guests in disposable
isolated workers. Admit no customer container, server code, build hook,
runtime function or arbitrary project file. A separate platform API owns
requests, secrets, mail and data. Site code gets no administrative identity.

Use only TrustCode OS (Paçoca) with Skifflet as sole container engine.
The isolation unit is a fresh VM for one tenant, project, environment and
serving revision. Replicas use separate guests. Preview cannot share a guest,
disk, identity, origin or data with live traffic. Fence old owners before
reassignment. Destroy the guest and its keys after retirement. Never reuse
a ledger across binary or policy changes.

The scheduler must bind the tuple to a unique guest, host failure domain,
signed OS and engine artifacts, storage identity, policy hash, image manifest
and resolved project revision. Require independent placement verification.
A Compose name, container namespace or self-reported label is insufficient.
Reject missing, duplicate, expired or contradictory bindings before routing.

Require an operator-only Unix endpoint, one pinned offline service,
read-only root, no user mounts, no terminal or credentials, bounded tasks,
CPU and memory, one private network without egress and a loopback HTTP
publication. No management API in the guest workload. The host must enforce
VM budgets including disk bytes, inodes and I/O with independent headroom
for management and neighbors. Fail admission if any limit is unenforceable.
Keep app data and backups outside the guest.

Use a dedicated customer fleet across independent failure domains, with
redundant ingress, scoped relays, isolated management and private data and
backup networks. Deny reachability to corporate services, the hypervisor,
metadata and neighbors. Expose only domain-verified HTTPS through the product
edge. Reject stale routes, wrong origins and unknown domains. Keep browser
credentials host-only on a separate administrative site. No public forwarding
through the synthetic gateway. No migration is implied.

## Alternatives and rejection

Shared controllers would need independently verified authorization, storage
and resource boundaries. Defer them. A VM alone cannot isolate shared API
state or prevent a full hypervisor disk. Require the
[qualification review](../qualification/hosted-sites.md) before reconsidering
paid use. Reject the candidate on any cross-scope result, unbounded resource,
lost acknowledged write or missing independent recovery evidence.

This proposal grants no deployment, destructive trial or release authority.
A maintainer records acceptance separately under [ADR 0001](0001-record-decisions-first.md).

## First local check

Review a closed hosted-site policy and deterministic Compose model, with
one reviewed image, one revision and the image's numeric UID and GID 65532.
Allow a single internal network and loopback TCP mapping. Refuse alternate
operations, credentials, commands, storage and broader resource settings.
Validate synthetic data and compile locally. No workload or host experiment,
placement assertion or change to the status of any decision is included.
