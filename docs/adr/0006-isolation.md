# ADR 0006 · Limit the trust boundary of the first experiment

**Status** Proposed · **Date** 2026-12-27

## Context

The launcher can perform privileged operations on the host. A bundle
describes mounts, credentials, namespaces and potentially executable hooks.
A trusted image alone cannot make an arbitrary runtime configuration safe.
The first experiment concerns supervision. It makes no claim about safe
multi-tenant execution.

## Decision under review

Use a disposable VM dedicated to the experiment, with no production access,
personal data, cloud credentials, shared host directories or exposed control
socket. Accept only fixed, operator-prepared local fixtures. Keep the
controller interface local and restrict write access to the operator.

### Protect service identity and observations

The operator supplies the [Service contract](0008-live-service-catalog.md)
through trusted local configuration. A bundle, environment variable or log
line cannot claim another Service's identity, declare a trusted Interface or
choose an Instance ID. A Dependency grants no access to its target.

Keep the first VM offline from the catalog. It requires no reporting token,
remote probe or traffic collector. A future integration must authorize writers
by trust domain, environment and host, and scope readers independently. Reject
out-of-scope reports. Export only approved metadata. An observed call may
prompt review but must never grant permissions or rewrite a contract.

### Before launch

- Compare the selected library revision with the matching Youki CLI startup
  path. Account for executable protection, file descriptor inheritance,
  environment filtering and privileges. Document any divergence and stop
  if equivalent protections cannot be established.
- Keep bundles and their parent directories under trusted ownership. Bind
  each invocation to a fixed configuration and root filesystem. Reject
  unexpected path changes, symlinks outside that boundary and writable
  configuration. Never execute caller-supplied hooks.
- Use an explicit allowlist for the [OCI Linux configuration](https://github.com/opencontainers/runtime-spec/blob/v1.3.0/config-linux.md).
  Reject unsupported settings before creation. Treat missing isolation
  features or controllers as a failed preflight.

### During execution

Require private process, mount, IPC, UTS and network namespaces. Use a
read-only root filesystem, a minimal device set and bounded temporary storage.
Disable privilege escalation, drop capabilities and require an explicit
seccomp policy. Keep the application unprivileged. Supply no host management
sockets, service notification credentials or unrelated open descriptors.

Bound memory, process count and CPU in the service subtree. Verify the
effective limits from the host. Keep result capture outside any child
subgroup that the workload could exhaust. Distinguish a controller outage
from loss of the host manager or journal.

### On failure

Verify partial creation leaves no runnable workload, stale mount or
unaccounted process. Preserve diagnostic evidence without copying environment
values, credentials or raw bundle contents into public reports. If ownership
is uncertain, stop the test and discard the VM after collecting safe evidence.

## Alternatives and consequences

User-supplied bundles and rootless operation are valuable future cases.
They change path resolution, identity mapping and delegation requirements.
A narrow trusted fixture lets us test failure handling first. Passing this
experiment cannot establish the safety of untrusted workloads.

## Rejection criteria

Block the experiment if baseline protections cannot be demonstrated. Stop
immediately on unexpected host access, leaked control descriptors, effective
privileges outside policy or a workload running outside its owned subtree.
