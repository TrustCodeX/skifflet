# ADR 0079 · Discover Compose services from committed engine state

**Status** Proposed · **Date** 2026-12-31

## Context

The [private discovery pilot](0078-private-pulse-failover.md) demonstrates
expiry and readmission for a single, explicitly mapped HTTP slot. Its
publisher knows a Compose file, service name, image and target port. An
operator needs to discover the services actually managed by the engine,
including internal workers and services without a health check. A project
file may have changed since deployment.

## Decision under review

Add a negotiated, read-only catalog operation on the existing private
Linux API. The Rust controller enumerates active OCI Compose projects in
the caller's authorized scope. Allow an exact project filter. Require the
current offline Compose policy and reject unsupported sessions. The
operation takes no Compose file, image, command, URL or destination.
Discovery requires no external collector, network access or new database.

Return a bounded snapshot with an observation time and a short lifetime.
Identify each service within its engine and project. Preserve the service
revision, image digest, workload slot, invocation and confirmed live
instance separately. Discover arbitrary names supported by the existing
Compose admission rules. The preview currently supports one slot per
service. Include members with no live instance so a caller can distinguish
them from a missing project. A completed down removes the project.

Use the same runtime observations as Compose status. Only a confirmed
live instance can supply bindings. Distinguish internal addresses scoped
to a project network from loopback TCP publications. Never synthesize a
binding from a requested port. Keep missing health evidence unknown and
container health separate from interface readiness. A publisher must still
map the service and interface, authorize the destination and prove caller
reachability under [ADR 0023](0023-versioned-catalog-reports.md).
Discovery alone cannot grant traffic or register an untrusted host.

Use an allowlist of response fields. Exclude arguments, raw logs, secrets,
environment values, mount paths and private policy content. Reject the
whole snapshot on conflicting identity, inconsistent observations or
overflow. Do not treat an observation error as an empty inventory.

## Alternatives and consequences

Polling each known Compose file couples discovery to deployment inputs.
Direct SQL readers lack live network ownership and duplicate the engine's
reconciliation rules. A controller operation can share the existing
observation path. Bound work to the preview limits and keep it out of
startup and supervision. External consumers still own expiring leases
and health probes. Switching off a consumer does not stop a service.

## Validation and rejection criteria

Check multiple projects with overlapping names, unprobed workers,
multiple bindings, a replacement reusing a port, missing live evidence,
stopped members, a removed project, denied scope and malformed input.
Verify that private fields do not cross the API and reads leave state
unchanged. Exercise the protocol with an isolated fixture.

The [single-host pilot](0077-persistent-http-pilot.md) binds stored state
to the installed engine binary. Validate the same Rust projection against
live read-only Compose status separately on each approved node. Keep
synthetic observations separate from real ones. Do not substitute a new
binary into either live ledger. Report the exact boundary between the
shadow test and the native controller test.

## Outcome

Pending review.
