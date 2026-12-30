# ADR 0025 · Measure Docker Compose compatibility by observable behavior

**Status** Proposed · **Date** 2026-12-28

## Context

An operator wants to keep one project in version control and choose the
engine at deployment time. Parsing a file says little about what survives
a restart, who can reach a published port or whether a second `up` changes
anything. The [Compose Specification](https://github.com/compose-spec/compose-spec/blob/main/spec.md)
describes the model. The [Docker Compose reference](https://docs.docker.com/reference/compose-file/)
and a named release of the client and Engine define the comparison target.

## Decision under review

Aim for full coverage of the Compose model and command behavior for each
declared target. Start with Linux on one host. Require no Skifflet keys,
file conversion or running Docker daemon on the native path. Track three
independent claims. Verify each against its own reference observations.

| Claim | Proposed entry point | Reference observation |
| --- | --- | --- |
| Same project | `skifflet compose config` | Normalized model, active services, diagnostics and rejected inputs compared with [docker compose config](https://docs.docker.com/reference/cli/docker/compose/config/). |
| Same behavior | `skifflet compose up` and [project operations](0029-compose-project-lifecycle.md) | Reachability, data, readiness, identity changes, exit status and remaining resources after each command. |
| Same client | Unmodified `docker compose` against the [optional local adapter](0030-docker-engine-api.md) | Client-visible results and errors across the actual Engine API exchanges. |

### Resolve the project before acquiring resources

1. The client records ordered files, project directory, explicit environment
   sources, selected services, [profiles](https://docs.docker.com/reference/compose-file/profiles/)
   and [project name precedence](https://docs.docker.com/compose/how-tos/project-name/).
   Preserve source locations. Bound input size, expansion and nesting.
2. Apply [interpolation per file](https://docs.docker.com/reference/compose-file/interpolation/)
   before [merging](https://docs.docker.com/reference/compose-file/merge/).
   Honor overrides, resource-specific merge keys, fragments, explicit
   resets, [includes](https://docs.docker.com/reference/compose-file/include/)
   and their path bases. Detect cycles. Keep interpolation
   inputs distinct from the environment passed into a container.
3. Normalize short and long forms into typed, versioned project data.
   Preserve missing, empty and explicitly cleared values, argument order,
   resource references and defaults. Validate the graph after selection.
   Resolve local files only within approved roots. Reject an unsupported
   remote include without fetching it.
4. The controller revalidates the selected operation against the host
   profile and caller permissions. Return the file, service, field,
   requested behavior and reason for every unsupported active requirement.
   Reject the native plan before pulls, builds, allocation or teardown.
   A missing capability must never silently weaken a limit or widen access.

Keep configuration review side-effect free. Do not contact a registry,
execute a provider, read secret contents or print sensitive values in
a compatibility report. Use synthetic values in normalization comparisons.
A redacted preview cannot count as byte-equivalent CLI output. Revalidate
inputs and resource ownership when applying a previously reviewed plan.

### Generalize one Linux capability at a time

Use the [service policy](0054-compose-service-policy.md) for the next
bounded subset. Record interpolation sources, service environment files
and external secret references independently. Follow the
[Linux review sequence](README.md#linux-compose-review-sequence) through
multi-project isolation, network and storage lifetimes and reconciliation.
Keep the counter below as a small regression case. Require the separate
[four-service comparison](0038-docker-conformance.md#four-service-comparison)
before extending a claim to a complete application.

### Publish a compatibility matrix

Use one row per feature, command and interacting option set. Record the
specification revision, Docker Compose and Engine versions, negotiated API
when applicable, OS, architecture, Skifflet revision, fixture digest,
observed differences and evidence link. Track **untested**, **unsupported**,
**partial** and **verified** separately. A partial row must name its limits.
Invalidate affected results when versions or assumptions change.

Cover [images and builds](0026-image-management-and-oci-storage.md),
[mounts](0027-volumes-and-bind-mounts.md), [networks](0028-networking-and-ports.md),
configs, secrets, health, resource and security settings, lifecycle commands,
profiles, [deploy](https://docs.docker.com/reference/compose-file/deploy/),
[develop](https://docs.docker.com/reference/compose-file/develop/) and
provider extensions. Record backend requirements explicitly. Include new
features as the target evolves. Keep CLI compatibility and platform-specific
exceptions visible even when the native project runs successfully.

## Alternatives and consequences

Shelling out to Docker Compose would tie the native client to another
installation. Hand-written YAML translation would miss merge and selection
semantics. Use the reference CLI as a differential test oracle on an
independent host. Prefer a replaceable parser behind the normalized model.
Withhold a compatibility claim and disable an affected operation on drift.

## Validation and rejection criteria

### First acceptance project

Use the same files on fresh, independent guests. The example uses fictional
images. A future approved test must preload identical reviewed images on
both sides and record their digests. The database exposes a test readiness
command. The web fixture reads and writes synthetic records through it.

```yaml
name: counter
services:
  web:
    image: example.invalid/web:1
    ports:
      - "127.0.0.1:18080:8080"
    depends_on:
      db:
        condition: service_healthy
  db:
    image: example.invalid/db:1
    volumes:
      - data:/var/lib/counter
    healthcheck:
      test: ["CMD", "/ready"]
volumes:
  data: {}
```

Compare normalized configuration, delayed database readiness, name lookup,
loopback-only publication and a conflicting port. Write a record, repeat
`up`, recreate the database, restart the controller, then run `down` and
`up`. Verify the data and the absence of a database host binding. Compare
an invalid override and an unsupported mount before any host changes.
Test volume deletion separately with disposable data. Reject silent option
loss, an unreported difference or any dependency on the reference engine.

## Outcome

Open for review. On 2026-12-28 Docker Compose v5.7.0 processed the YAML
above offline with `-f - config --format json`. It resolved `counter_data`,
`counter_default`, the health condition and one loopback publication.
Adding `-p counter2` changed both generated resource names. Changing the
dependency to an undefined service failed validation. This checks only
the reference input. No image was pulled or service started. Compose
support remains outside the [first alpha](0024-alpha-release-criteria.md).
