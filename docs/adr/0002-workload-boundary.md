# ADR 0002 · Start with a local OCI bundle on one Linux host

**Status** Proposed · **Date** 2026-12-27

## Context

A registry pull, a network setup failure and a lost exit status can all look
like a failed deployment. We need an experiment that can isolate the last
failure. The [OCI bundle format](https://github.com/opencontainers/runtime-spec/blob/v1.3.0/bundle.md)
gives the launcher an explicit input, a configuration and a root filesystem.

## Decision under review

Use one disposable Linux VM with systemd as PID 1 and a unified cgroup v2
hierarchy. Start with a trusted, locally prepared bundle on x86-64. Record
the kernel, distribution, systemd build, enabled controllers and security
modules. Verify the required capabilities before starting a workload.

Use a foreground, non-interactive process with no privileged devices, external
network access or persistent data. Run the application as a non-root user.
The launcher may require host privileges inside the test VM. Keep those
privileges separate from the workload. See [ADR 0006](0006-isolation.md).

| Input fixture | Question it answers |
| --- | --- |
| Long-running service emitting numbered lines | Does it survive loss of the engine with its output intact? |
| Short job exiting with status 0 or 42 | Does a fast exit retain the correct result? |
| Process that handles or ignores termination | Does the stop policy distinguish graceful exit from forced termination? |

One invocation means one attempt to run one bundle. Disable automatic restarts
for these fixtures so a replacement cannot masquerade as a survivor.

### Model the first host

Use the [service model](0008-live-service-catalog.md#service-model) in the
fixture descriptions and local evidence from the start. Give each fixture a
Service key in a dedicated test environment. Record an Instance ID when the
attempt creates a workload. A controller restart must preserve that ID.

For example, a short job named `fixtures/exit-42` has no offered Interfaces
and no declared Dependencies. A second run keeps the Service key but gets
a new invocation and, if created, a new Instance. An explicitly empty contract
differs from a missing declaration. Neither case requires a network listener,
a reporter or a catalog process on the VM.

## Alternatives and consequences

Starting with image pulls would also require authentication, digest and
platform selection, layer verification, unpacking and storage management.
Using a prepared bundle defers those decisions. It also means a successful
test says nothing about pulling or running arbitrary images.

The [Compose strategy](0025-compose-compatibility.md) defines future
interoperability goals. Builds, Compose projects, the Docker API,
multi-host scheduling, rootless operation, interactive terminals and
live migration remain outside this experiment.

## Revisit when

Expand the workload set only after the [failure tests](0007-evaluation.md)
produce reproducible results. If bundle preparation requires a running
container engine on the test host, the dependency boundary needs revision.

## Outcome

The [OCI trial](../../experiments/stage1/results/README.md) exercised all
three fixture behaviors. Keep this boundary for the [Linux alpha](0024-alpha-release-criteria.md).
The [Mac image and terminal trials](0015-macos-linux-guest.md) use separate
profiles. Their exceptions do not expand the Linux workload set.
