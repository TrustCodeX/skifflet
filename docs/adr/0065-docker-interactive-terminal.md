# ADR 0065 · Interactive Docker run and exec sessions

**Status** Proposed · **Date** 2026-12-30

## Context

[Public Hub jobs](0064-public-docker-jobs.md) return bounded streams after
exit. A shell needs a controlling terminal while it runs. The original
Docker client also distinguishes an attached container start from an exec
session in an existing container. Their owners and exit statuses differ.
[Native Linux terminals](0046-linux-tags-and-terminal.md) already establish
a private console and a single foreground owner.

## Decision under review

Offer an explicit, local terminal grant on the standalone endpoint.
Keep non-interactive requests separate. Use the original Docker CLI on
a temporary Unix context. Preserve the default context. The unprivileged
[adapter](0030-docker-engine-api.md) translates the supported Engine API
requests. Only the native engine may authorize the target, control its
runtime and own the terminal. Never pass a host terminal or a privileged
management socket to the workload.

For `docker run -it`, reserve a container and associate its attachment
with that exact object before launching its main process. Relay the
real PTY in both directions. Report the main process status through wait.
On owner loss end the interactive workload and collect the attempt.

For `docker exec -it`, reserve a single-use exec ID bound to the full
container ID and current invocation. Recheck the live process identity,
image approval and terminal grant at start. Enter the existing namespaces,
root and workload cgroup. Share the existing CPU, memory and task budgets.
Keep the additional process at the same unprivileged UID and GID, with
empty capabilities and no new privileges. Require the workload seccomp
filter before executing any image code. The libcontainer 0.9.0 tenant
builder reconstructs Linux settings without copying the original seccomp
section. Verify enforcement independently and fail closed on any mismatch.

Report the exec result separately. Losing the exec connection must end
the additional session and preserve the original workload. Exit of the
main process invalidates outstanding exec handles. Do not retry an
uncertain start or redirect an old handle to a reused name.

Limit the first profile to an explicit `sh` command and one active
terminal per container. Use a private devpts instance, raw Docker TTY
stream framing and validated resize requests. Forward ordinary input and
terminal control characters. Filter untrusted display controls. Bound
input to 256 KiB, output to 1 MiB and session lifetime to 60 seconds.
Enforce limits even if a reader stalls. Keep terminal bytes out of
persistent job logs. Exclude reconnect, arbitrary identity changes,
privileged exec, environment overrides and remote sockets.

## Alternatives and consequences

Running another container would give the shell a different process tree
and writable scratch space. A pipe cannot provide job control or window
size semantics. A host shell would grant access outside the workload.
These constraints limit terminal programs and require explicit rejection
of unsupported options.

## Validation and rejection criteria

Use Docker CLI 29.9.3 on a disposable Linux amd64 guest with offline
copies of the two reviewed Alpine and BusyBox images. Keep at most two
containers, UID and GID 65532, a read-only root, one CPU, 64 MiB and
32 tasks each including exec. Use synthetic input, no network, mounts
from the host, credentials, published ports, firewall changes or reboot.

Drive the original client from a real terminal. Check terminal detection,
resizing, input, exit status, disconnect and deadline. Verify scratch
visibility, namespace and cgroup membership, privilege restrictions,
seccomp enforcement and main process continuity across exec. Reject
stopped targets, stale sessions, concurrent attachment and privilege
changes. Check the non-interactive path and account for every process,
socket and terminal after cleanup. Record results and limitations before
claiming either operation.

## Outcome

The [Linux terminal trial](../../validation/v0270/README.md) verified
both flows with the original client. The exec shell shared all six
namespaces and the existing workload cgroup. It returned 31 without
changing the main process result. A disconnected exec preserved the
parent. An idle foreground shell exited with status 0 at the deadline.
This proposal leaves reconnect, general exec commands and separate
timeout reporting open.
