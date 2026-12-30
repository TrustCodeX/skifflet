# ADR 0037 · Distribute the engine and clients as independent packages

**Status** Proposed · **Date** 2026-12-28

## Context

The existing [Debian package](0031-linux-alpha-package.md) named
`skifflet` contains the alpha executable. [Paçoca Live](0032-pacoca-live-provisioning.md)
installs that exact artifact and recovers a dedicated state volume.
A future installation should allow a headless Linux host, a Mac developer
and a Desktop user to select different components without changing who
owns the engine.

## Decision under review

Treat the following names as proposed distribution units. Document each
unit's executable owner, target architecture, supported peers, installation
effects and removal behavior in its release manifest.

| Proposed unit | Linux | macOS on Apple silicon |
| --- | --- | --- |
| `skifflet-engine` | Controller, launcher, matched helpers and service definitions | ARM64 Linux payload in the verified guest image only |
| `skifflet-cli` | Owns the native `skifflet` command | Native host command |
| `skifflet-compose` | Optional project planner | Optional host planner |
| `skifflet-docker-api` | Optional adapter, disabled by default | Optional host adapter after guest delegation qualifies |
| `skifflet-vm` | Absent | Manager and verified guest distribution |
| `skifflet-desktop` | Optional graphical client | Optional application |
| `skifflet` | Future default selection of engine and CLI | Future default selection of VM manager and CLI |

The SDK is a library dependency. No background SDK service is needed.
Desktop, Compose and the adapter must never be transitive dependencies
of a default install. Installing a client cannot start an engine, boot a
guest, register a Docker context or enable a privileged endpoint.

### Install and update deliberately

Publish a compatibility table per OS, architecture and channel. Record
artifact digests, provenance, signatures, protocol ranges and state schema.
Verify signed repository metadata and package integrity on Linux. Require
signed, notarized Mac artifacts and verify the guest independently. Start
with separate qualification for Linux amd64 and Mac arm64 with a Linux
arm64 guest. A passing Debian test cannot qualify either ARM64 artifact.

Allow independent client updates within [negotiated capabilities](0034-public-api-and-rust-client.md).
Keep the controller, helpers and runtime policy at one compatible revision.
Refuse a transition with active attempts, pending evidence or an unsupported
schema. Preserve a verified backup and a documented recovery path before
a state migration. Never open a migrated ledger with an incompatible binary.

Reserve the existing package name and file ownership for the pinned alpha
until a reviewed transition can transfer them atomically. Keep its channel,
digest, manual startup and Paçoca provisioning unchanged. Test the future
metapackage on fresh systems first. Block ambiguous upgrades and conflicting
file ownership. Removing a client or metapackage must preserve other selected
components. Retain engine state, named volumes and VM disks by default.
Data deletion is a separate, explicit operation.

### Keep upgrades distinct from project recovery

Qualify the [state transition](0058-project-reconciliation.md) for each
supported upgrade pair. Installing a new binary cannot authorize schema
migration, import of an experiment directory or workload restart.
A package downgrade needs a compatible schema or verified restoration
plan. Keep the existing alpha installation outside this path.

## Alternatives and consequences

One installer simplifies discovery but couples server upgrades to a desktop
release. Separate units add dependency and signature checks. A default
selection keeps the common install small. Withdraw a failing artifact
without silently switching channels or replacing the user's installation.

## Validation and rejection criteria

Test minimal install, adding and removing each optional unit, an interrupted
update, invalid signature, incompatible SDK and reinstall with retained data.
Check installed dependencies, idle processes, command ownership and socket
permissions. Repeat the pinned Live recovery test separately. Reject an
implicit service start, unexpected graphical dependency, stale helper,
lost state or a change to the existing alpha's resolution.

## Outcome

Open for review. Only the [current alpha instructions](../../packaging/deb/BETA.md)
describe the beta package. This proposal publishes no new artifacts.
