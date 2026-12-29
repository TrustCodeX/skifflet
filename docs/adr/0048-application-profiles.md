# ADR 0048 · Run larger application images with explicit per-container limits

**Status** Proposed · **Date** 2026-12-29

## Context

[ADR 0047](0047-public-hub-policy.md) introduced public repositories under
a local trust policy. The small-image budget, ELF-only lookup, fixed
resource allocation and image-only environment exclude common application
runtimes. An entrypoint script may replace itself with the application
without changing the PID. Recording the script as the running executable
would give the supervisor an incorrect identity.

## Decision under review

### Bound the import and launch paths together

Keep public imports separate from the historical reviewed profiles.
Admit at most 128 MiB compressed and 384 MiB expanded per application
image. Bound file count, depth and individual descriptors. Keep the
importer unprivileged, below a 2 GiB controller budget, and check
available disk before staging. Retain the [content checks](0026-image-management-and-oci-storage.md)
and atomic publication. Use the same bounds during verification, bundle
construction and recovery. Never run a script on the build host or during
import.

### Resolve executable identity inside the image

Support an executable entrypoint with a bounded absolute shebang and a
verified Linux amd64 ELF interpreter in the immutable root. Refuse
ambiguous interpreter arguments, chains and escapes. Preserve literal
Entrypoint and Cmd behavior. Allow a supervised transition from the
interpreter to a verified command in the image. Keep the existing PID,
start time, manager invocation and cgroup checks. Do not substitute a
host interpreter or evaluate the command in a host shell.

### Bind launch options to a receipt

Use the local API to carry explicit environment assignments and resource
limits. Validate at the controller even for direct API callers. Scope
overrides to operator-authorized public-image jobs. Preserve the image
environment except for explicitly replaced keys. Reject duplicate,
invalid or unauthorized names. Never inherit the operator environment.
Use synthetic, non-secret values because the private ledger and bundle
retain execution inputs. Keep values out of normal inspection output.

Express memory, CPU quota and task count separately. Retain 64 MiB,
half a CPU and 32 tasks by default. Cap a request at 256 MiB, one CPU
and 64 tasks. Persist normalized inputs before launch. Changing them
under an existing request key must conflict. Apply and independently
read back all three cgroup v2 controls before handoff. Fail closed on
a mismatch. Inspect and recover the effective values without consulting
the original terminal.

## Alternatives and consequences

Per-image launchers would duplicate entrypoint behavior and couple a
runtime release to each new image. An unrestricted shell fallback would
obscure the executable identity. Larger roots cost more to import, verify
and collect. The trial keeps at most two simultaneous workloads and
excludes writable image roots, host mounts, registry credentials,
workload networking and changes to the published package.

## Validation and rejection criteria

Use a fresh disposable Linux amd64 deployment and independently reviewed
official Node.js and Python Alpine platform digests. Restrict temporary
HTTPS egress to the importer UID and timed registry destinations for at
most 120 seconds. Verify restoration before launching either application.
Use synthetic data for a Node.js transformation and a Python SQLite job.
Check the original script, environment separation, different live limits,
request replay, refusal paths, offline recovery and complete collection.
Both workloads must use UID 65532, no capabilities, no new privileges,
seccomp and a read-only root with private scratch.

Reject partial publication, host environment inheritance, ambiguous script
resolution, resource drift, false claims of a running application or any
workload left behind.

[ADR 0049](0049-application-network.md) proposes opt-in private networking for these jobs.

## Outcome

Open for review. This is a Linux developer experiment.
