# ADR 0038 · Qualify Docker interoperability with independent comparisons

**Status** Proposed · **Date** 2026-12-28

## Context

Parsing a Compose file cannot establish that a database will keep its data.
Listing a container with the Docker CLI cannot establish that the Compose
plugin can recreate it. A developer needs to know precisely which operations
work against which engine, client and host versions.

## Decision under review

Turn the [three compatibility claims](0025-compose-compatibility.md)
into separate suites. Run a pinned Docker reference and a Skifflet candidate
in independent, clean environments. Use identical synthetic inputs and
reviewed image digests for the target architecture. The candidate must
work without a Docker daemon. Keep Docker clients out of the native path.

| Suite | Comparison | Evidence required |
| --- | --- | --- |
| Project files | Reference `docker compose config` and proposed `skifflet compose config` | Normalized model, profile selection, overrides, relative paths, diagnostics and refusals before side effects |
| Runtime behavior | Same project through each native lifecycle | Independent probes of readiness, DNS, ports, writes, exit status, identity and cleanup |
| Original clients | Unmodified Docker CLI and Compose plugin against the [adapter](0030-docker-engine-api.md) | Negotiation, observed API exchanges, output, errors, events and retained resources |

### Start with a narrow claim

Use an isolated [Docker context](https://docs.docker.com/engine/manage-resources/contexts/)
named `skifflet` for the candidate. Use explicit context selection
for these future tests. Never change the user's current context or replace a Docker socket.

1. Compare `docker --context skifflet ps` with an empty inventory, then a
   running and a stopped container. Cover `-a`, filters, labels and machine
   output. Correlate full IDs with native inspection. Stop the adapter and
   require a visible failure without falling back to Docker.
2. Exercise the [counter project](0025-compose-compatibility.md#first-acceptance-project)
   through native commands first, then repeat with the original Compose
   plugin on fresh state. Delay database readiness. Verify local publication,
   absence of direct database exposure, persisted writes, repeated `up`,
   replacement, controller loss, `down` and explicit owned-volume removal.
3. Compare failures for conflicting ports, unsupported mounts, interrupted
   requests, stale IDs and disconnected streams. Inspect partial resources
   after each client failure. Require native preflight to reject unsupported
   active requirements before allocation. Account for successful earlier
   requests from the original client separately.
4. Expand to a public development fixture with a frontend, API, PostgreSQL
   and Redis. Run unchanged files on Linux and, independently, on the
   [Mac guest](0035-persistent-macos-vm.md). Test edits through explicitly
   granted paths, host access and recovery after guest restart. Use synthetic
   data and no private projects or credentials.

### Four-service comparison

For the [v0.20 review](0058-project-reconciliation.md), compare native
Compose behavior on two independent Linux guests before considering
the adapter. Use one unchanged public project, the same synthetic inputs,
pinned platform images preloaded on both hosts and explicit loopback
publication. Keep the candidate free of Docker services. Put application
code in the API image. Any required YAML edit or engine-specific image
invalidates the unchanged-project claim.

| Fixture | Positive observation | Negative control |
| --- | --- | --- |
| Nginx | Guest loopback reaches the API through the proxy | No direct database path from the front network |
| API | Waits for healthy dependencies and commits an invoice | A delayed required provider holds startup |
| PostgreSQL | The committed total survives API replacement and ordinary teardown | No guest database listener or duplicate writer |
| Redis | A repeat read produces an observable cache hit | Clearing disposable cache entries leaves the SQL total intact |

Record initial startup, repeat `up`, API-only revision, collected
identities, restart, ordinary `down` and fresh `up` in the same order.
Compare observable results rather than internal identifiers. Record
controller interruption and boot recovery as separate fault cases.
Keep secret delivery or operator grants that lack an equivalent reference
path in separate rows. Never silently remove them from a failing case.

Propose unprivileged normalization and policy regression tests for each
pull request. Reserve privileged comparisons for separately approved
disposable guests. Record skipped cases as untested. Keep the smaller
[acceptance project](0025-compose-compatibility.md#first-acceptance-project)
to diagnose regressions without the full application.

### Publish the limits

Record the host and guest profiles, client, plugin, reference Engine,
negotiated API, candidate revision, fixture digest, options, result and
sanitized evidence for each row. Compare identities by their lifetime and
relationships across runs. Normalize only documented nondeterminism such
as generated IDs. Preserve meaningful ordering, binding addresses and
error categories. Store no raw request bodies, tokens or environment values.

Use **untested**, **unsupported**, **partial** with named gaps, or
**verified** for the exact combination. Mark affected rows untested on
version or fixture changes until rerun. A passing row cannot promote a
different suite, architecture or release.

## Alternatives and consequences

A single compatibility percentage hides differences in data retention and
access. Independent suites cost more but let a maintainer withdraw one claim
without disabling unrelated native functionality.

## Validation and rejection criteria

Introduce a known lost write, an extra port binding and a missing event
in separate comparison fixtures. Require the suite to detect each mismatch.
Reject a claim based only on exit zero, local parsing, response snapshots
or an adapter that silently forwards unsupported calls.

## Outcome

Open for review. The [reference configuration check](0025-compose-compatibility.md#outcome)
is evidence for the input only. The [Linux shop trial](../../validation/v0210/README.md)
adds paired native execution evidence for one project. Port publication
and volume inventory differed. Original-client compatibility is untested.
