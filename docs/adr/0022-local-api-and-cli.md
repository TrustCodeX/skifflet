# ADR 0022 · Expose an invocation-aware local API and CLI

**Status** Proposed · **Date** 2026-12-28

## Context

A client can lose a reply after the controller has committed a request.
A Service can have two replicas, and a workload can acquire a new Instance
between listing it and requesting a stop. Repeating a command by Service
name alone can launch a duplicate or stop the replacement. The
[recovery rules](0005-recovery.md) must be visible to the operator.

## Decision under review

### Keep control local

For the [Linux engine](0020-integrated-rust-engine.md), use a private Unix
domain socket on the guest in a controller-owned directory. Authenticate
the local peer using kernel credentials and authorize every operation
against the configured operator and scope. Deny by default. No TCP
listener, forwarded socket, remote control or access from workloads.
Only the controller issues privileged requests to the manager.

Use bounded, length-delimited JSON requests and replies. Require a protocol
version, operation and validated arguments. Reject unsupported versions,
unknown fields, duplicate keys and oversized frames before mutation.
Bound requests, output pages and waits. A client disconnect ends its wait.
It cannot implicitly cancel or undo an accepted request.

### Keep the alpha contract private

The [public API and SDK proposal](0034-public-api-and-rust-client.md)
retains the identity, receipt and outcome rules below. A new endpoint
would negotiate versions and capabilities before accepting commands.
An independently updated client must fail visibly against a private-only
alpha. Keep the trial socket restricted to its existing operator.

The [Desktop client](0036-native-desktop.md) would use the same typed
requests as the CLI. No client may infer permission to stop an invocation
from permission to list it. Any future [Mac integration](0035-persistent-macos-vm.md)
must authenticate the delegated principal in the guest and leave this
private socket inaccessible to the host.

### Identify the target and the retry

A workload names one replica. The controller resolves its Service,
immutable declaration revision and approved bundle from local configuration.
The client cannot submit arbitrary OCI JSON, executables, hooks, mounts,
environment variables or unit properties.

| Proposed command | Contract |
| --- | --- |
| `run WORKLOAD --revision REV --request KEY` | Admit one attempt against the reviewed profile. Return the receipt as soon as intent is durable. |
| `ps` | List scoped workloads with active or unresolved attempts, including both IDs when creation is confirmed. |
| `inspect INVOCATION` | Show intent, creation, handoff, execution, stop, result, evidence gaps and cleanup independently. |
| `logs INVOCATION` | Return a bounded page from the matching journal identity. Identify retention gaps. |
| `wait INVOCATION` | Return the recorded terminal result, an unresolved outcome or a client deadline. |
| `stop INVOCATION --request KEY` | Request [cancellation or shutdown](0021-startup-cancellation-and-deadline.md) for this invocation only. A receipt never implies exit. |
| `rm INVOCATION --request KEY` | Retry verified cleanup of a resolved, inactive invocation. Preserve receipts and history. No forced deletion. |

Persist each mutation key with the authenticated caller, resolved workload,
operation, exact target and canonical input. Enforce uniqueness of the key
within that caller and workload. Check the receipt before checking whether
a **new** attempt is admissible. Return the original receipt on an identical
retry, even after exit or replacement. Reject changed inputs for that key.
Keep receipts throughout the alpha ledger's lifetime. Refuse new submissions
when storage is exhausted. Never silently recycle keys.

For example, after a lost reply, repeating
`skifflet run checkout-a --revision v1 --request order-17` returns the same
invocation. A later stop naming that invocation cannot target a new run of
`checkout-a`. Require a fresh key and resolution of the old attempt before
another run. A failed creation has an invocation and no Instance.

### Separate command success from workload results

Return a versioned envelope with a stable outcome, request receipt when
applicable, identities, observed phase and optional result or error reason.
Expose distinct outcomes for rejection, conflict, acceptance, pending work,
unknown evidence, quarantine and completion. Support human output and
`--json` from the same response. Keep diagnostics on stderr. A successful
query exits zero even when it returns a recorded application exit of 42.
Use a nonzero CLI status for rejected requests, unavailable transport,
expired waits or an unresolved `wait`. Preserve the structured reason.
Never map a signal or unknown result to an invented application code.

Reserve `services`, `instances`, `dependencies`, `consumers` and
`impact drain HOST` for the [read-only catalog](0023-versioned-catalog-reports.md).
An impact query selects a frozen, scoped view and explains uncertainty.
It cannot request maintenance, probe a destination or acquire write access.

### Scope future Compose commands separately

The [native project commands](0029-compose-project-lifecycle.md) target a
scoped project and container generation. Preserve the [configuration
review](0025-compose-compatibility.md#resolve-the-project-before-acquiring-resources)
as a read-only operation. Before mutation translate the validated plan
into explicit controller actions. The native `rm INVOCATION` command never
acquires project teardown or volume deletion semantics.

The [optional Docker protocol](0030-docker-engine-api.md) has its own
socket, versioning and client-visible exit conventions. It cannot relax
controller admission or silently map a container ID to a new invocation
on retry. Keep the private native socket and its framing unchanged.

## Alternatives and consequences

Direct database access would expose private evidence and couple clients to
storage migrations. A remote Docker-compatible API would require a larger
authority and compatibility contract. A local protocol adds versioning and
receipt retention costs. Disable the client endpoint on protocol failures
while existing units and independent result capture continue.

## Validation and rejection criteria

Lose replies before and after commit, race two callers on one workload,
retry an old key after replacement and interrupt a wait. Check a failed
creation, exit 42, missing journal interval, repeated cleanup, conflicting
evidence, malformed frames and unauthorized peers. Require one invocation
per accepted start, no cross-scope reads and no effect on a replacement.
Reject any implicit retry with a new key or client loss that stops a unit.

## Outcome

Open for review. The [stage 9 CLI](../../experiments/stage9/README.md#local-commands)
exercised all seven lifecycle commands with a single root operator and
fixed workloads. Its bounded journal tail has no continuation cursor.
The [stage 10 CLI](../../experiments/stage10/README.md#use-the-linux-cli)
added read-only inventory, dependency and impact queries with a separate
isolated reader. Distributed evidence is explicitly synthetic.
The [Mac prototype](../../experiments/macos/README.md) has a separate
session and exit-code contract.
