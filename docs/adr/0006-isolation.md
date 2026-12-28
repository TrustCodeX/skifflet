# ADR 0006 · Limit the trust boundary of the first experiment

**Status** Proposed · **Date** 2026-12-27

## Context

The launcher can perform privileged operations on the host. A bundle
describes mounts, credentials, namespaces and potentially executable hooks.
A trusted image alone cannot make an arbitrary runtime configuration safe.
The first experiment concerns supervision. It makes no claim about safe
multi-tenant execution.

## Decision under review

### Prepare a disposable guest

Use the [reference VM](0010-host-compatibility.md) with a clean snapshot
and no production routes, personal data, cloud credentials, shared host
directories or exposed control socket. Limit management access to SSH from
the private management network, using a key and a regular account with
`sudo`. Disable direct root login and agent forwarding. Keep the operator's
private key off the guest. Apply updates before freezing the guest for trials.
Block external workload traffic and access to the management network.

Keep the controller interface local and restrict access to the authorized
operator. The [proposed Linux socket](0022-local-api-and-cli.md) stays in
a private guest directory. Exclude it from workload and reader namespaces,
inherited descriptors and host forwarding. Run only fixed,
operator-prepared fixtures. Require explicit
[approval of the experiment](0001-record-decisions-first.md) before
implementation. A snapshot provides a way to discard the guest after a
fault. It cannot undo an external action.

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

### Separate future Compose privileges

A [Compose declaration](0025-compose-compatibility.md) expresses requested
behavior. The host operator still controls image trust, approved bind roots,
published addresses, secret access and isolation. Refuse an unsupported
request before mutation. Never let a project select a weaker security
profile, mount a control socket or supply privileged helper arguments.
Keep registry tokens, secret contents, expanded environment values and
private source paths out of reports and published test evidence.

The baseline below remains mandatory for the fixed fixtures. A future
mount, network or API experiment requires its own reviewed policy.

### Before launch

- For every [stage that runs a fixture](0007-evaluation.md), review a manifest with
  hashes of the fixture executable, root filesystem, configuration and
  seccomp policy, plus expected results, limits and deadlines. Reject drift.
  Apply the same safety limits to the controlled process before OCI testing.
- Before the first OCI run, compare the selected library revision with the
  [matching Youki CLI startup path](https://github.com/youki-dev/youki/blob/v0.9.0/crates/youki/src/main.rs).
  Account for executable protection, file descriptor inheritance,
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

Limit host privileges to trusted setup, supervision and teardown. The
initial profile uses no new user namespace. Check the [cgroup driver
selection](0012-cgroup-ownership.md) explicitly. Reserve an unused non-root
UID and GID on the guest for the fixture, for example 65532, with no
supplementary groups. Never use the SSH operator's identity.

| Boundary | Required fixture policy |
| --- | --- |
| Namespaces | Private PID, mount, IPC, UTS and network namespaces. Private mount propagation. No external interfaces or host network access. |
| Files | Read-only root, private procfs with sensitive entries masked or read-only, and no host bind mounts. Allow a private 8 MiB `tmpfs` for scratch with `nodev,nosuid,noexec`. |
| Devices | Allow only required access to `/dev/null`, `/dev/zero` and `/dev/urandom`. Deny other devices and device creation. |
| Privileges | Empty capability sets, `no_new_privs` and a reviewed per-fixture seccomp allowlist denying other system calls. |
| Descriptors | Closed or null stdin, stdout and stderr to the journal. No inherited control channels, notification environment, management sockets or credentials at exec. |
| Resources | Enforce [CPU, memory and task limits](0012-cgroup-ownership.md). Keep the result writer outside the workload leaf. |

Check the effective policy from the host before release and verify it with
bounded negative tests. Reject missing features, extra privileges and
unexpected descriptors. A failed check cannot select a weaker profile.

### On failure

Verify partial creation leaves no runnable workload, stale mount or
unaccounted process. Preserve diagnostic evidence without copying environment
values, credentials or raw bundle contents into public reports. If ownership
is uncertain, stop the test and discard the VM after collecting safe evidence.
Keep supervisor, journal and storage failures distinct from controller loss.
Restore the clean guest and repeat preflight before any further trial.

## Alternatives and consequences

User-supplied bundles and rootless operation are valuable future cases.
They change path resolution, identity mapping and delegation requirements.
A narrow trusted fixture lets us test failure handling first. Passing this
experiment cannot establish the safety of untrusted workloads.

## Rejection criteria

Block the experiment if baseline protections cannot be demonstrated. Stop
immediately on unexpected host access, leaked control descriptors, effective
privileges outside policy or a workload running outside its owned subtree.

## Outcome

The [30 stage 4 cases](../../experiments/stage4/results/README.md) cover
specific denials and resource limits. The [stage 6 reader](../../experiments/stage6/results/README.md)
and [stage 7 replay](../../experiments/stage7/results/README.md) ran with
socket creation denied. Keep those restrictions for offline analysis.
Live reporting, probes and traffic need a new scope and safety review.
