# ADR 0024 · Define the scope and release criteria for a Linux developer alpha

**Status** Proposed · **Date** 2026-12-28

## Context

The [proof of concept](0007-evaluation.md) produced separate experiments.
The [stage 5 comparison](../../experiments/stage5/results/README.md) used
a Python adapter and serial admissions on one vCPU. The
[local reader](../../experiments/stage6/results/README.md) observed real
OCI workloads on one guest. The [impact replay](../../experiments/stage7/results/README.md)
used seven simulated hosts. These results justify evaluating an integrated
build. They establish neither a release nor live distributed behavior.

## Decision under review

Target **v0.1.0-alpha.1** for developers using a disposable
[Debian amd64 guest](0010-host-compatibility.md). Support only fixed,
reviewed, non-interactive OCI bundles with the [baseline policy](0006-isolation.md).
Require local operation with reporting disabled. Offer an optional local
inventory and read-only impact analysis using explicitly labeled offline
inputs. The operator must be able to identify which facts came from the
engine and which were supplied by a scenario.

Keep arbitrary images, private registries, persistent volumes, external
workload networking, remote control, automatic drains, orchestration,
Docker API compatibility and production use outside this release. The
[Mac experiments](0015-macos-linux-guest.md) retain their own commands,
guest lifetimes and isolation exceptions. They confer no Linux feature
or platform guarantee.

### Keep interoperability claims separate

[Compose interoperability](0025-compose-compatibility.md) is a longer-term
goal. Neither native project commands nor the optional
[Engine API adapter](0030-docker-engine-api.md) is a first-alpha requirement.
Review the proposed identity, resource and retry boundaries when designing
the local engine. Require a separate scope and safety review before any
Compose experiment. Publish only claims backed by the versioned matrix.
A Linux result cannot qualify Mac file sharing or host port forwarding.

### Qualify future components independently

Keep the [product boundaries](0033-product-architecture.md) outside the
first alpha gates. For a later candidate, identify which of the following
claims its release notes make and link the corresponding evidence.

| Claim | Additional review required |
| --- | --- |
| Independently updated clients | [Protocol negotiation](0034-public-api-and-rust-client.md), authorization and retry across supported version pairs |
| Persistent Mac development | [Guest recovery](0035-persistent-macos-vm.md), grants, disk ownership and host-visible behavior |
| Optional graphical management | [Desktop removal and stale actions](0036-native-desktop.md) with live workloads and a separate headless install |
| Split distribution | [Package transitions](0037-cross-platform-packaging.md), including preservation of the pinned alpha and its state |
| Docker interoperability | [Separate comparison suites](0038-docker-conformance.md) for each supported client, command and host |

A version target alone grants no compatibility claim. Preserve earlier
results with their original scope when adding a new target.

### Require evidence at each milestone

The [stage 8 results](../../experiments/stage8/results/README.md) cover
a standalone experiment. Recheck its criteria against the integrated
candidate before release. [ADR 0001](0001-record-decisions-first.md)
requires separate agreement on scope and safety before each experiment.
Passing a stage grants no authority to run the next one or publish a release.

| Stage | Required evidence | Decision it informs |
| --- | --- | --- |
| 8 · Startup | [Cancellation and deadline matrix](0021-startup-cancellation-and-deadline.md#validation-and-rejection-criteria), including delayed release, launcher loss with the controller offline, immediate exits and late timeouts. At least 100 trials per applicable race. | Can a service outlive its startup budget without a stranded init or a resident helper? |
| 9 · Local engine | [Integrated Rust path](0020-integrated-rust-engine.md) and [CLI](0022-local-api-and-cli.md) on one shared ledger. Repeat applicable lifecycle, isolation and recovery checks from stages 0–4, including concurrent replicas, storage faults and reboot. | Can an operator recover and clean up the correct invocation without help from the driver? |
| 10 · Catalog | [Versioned host reports](0023-versioned-catalog-reports.md) from the engine. Repeat all four reader modes, preserve the 92 replay answers and add identity and unknown-state regressions. | Can a reader explain an impact prediction without influencing a workload? |
| 11 · Distributed validation | Separately approved isolated hosts, authenticated reports and controlled calls. Freeze predictions before an independent driver changes a fixture. Compare actual new requests per caller, restore the topology and reverify. | Required before claiming live distributed impact. |
| 12 · Cost and stability | Matched multicore profiles, active and sleeping workloads, serial and concurrent requests, repeated failures and sustained operation. Publish CPU, memory, throughput, latency distributions and failure counts with reader cost isolated. | Required before broader performance or operational claims. |

### Decide whether to tag the alpha

Evaluate stages **8–10** against one identified candidate revision.
Rerun affected checks after any relevant change. Stages 11 and 12 remain
separate from the first limited alpha. Require all of the following.

- Reproduce a clean build and installation from the recorded toolchain,
  lockfile, guest profile and reviewed inputs. Document preflight refusals,
  resource limits, known failures, removal and recovery of retained evidence.
- Demonstrate two replicas, controller loss, recovery of the same processes
  and replacement of just one replica. Run a short job exiting 42 and
  retrieve its original result after cleanup. Repeat with a stalled reader.
  Compare a proposed drain of B from A, D and E using the labeled offline
  scenario. Require reduced redundancy, blocked and unknown respectively.
  Confirm that the query changed no unit or route.
- Publish sanitized inputs, counts, failures and independent observations
  for the candidate. Show process inventory and whole-guest cost at idle
  and under a declared load. Keep the historical Docker comparison separate.
- Have a maintainer review unresolved findings, record the decisions needed
  for the supported profile and explicitly approve the release. Identify
  experimental features and unsupported environments in the release notes.

## Alternatives and consequences

Tagging the individual drivers now would give users several incompatible
control paths. Waiting for a complete distributed product would delay
feedback on local recovery. A limited alpha incurs packaging and support
cost while keeping failure cases reproducible. If a release fails a gate,
withhold the tag or withdraw the affected recommendation, preserve evidence
and return to the last reviewed setup. Never downgrade a live ledger in place.

## Validation and rejection criteria

Review a candidate from a clean guest using only its published instructions.
Block release for a missing required result, false success, unsafe teardown,
duplicate execution, identity conflict accepted as valid, unwarranted
certainty about a caller, isolation violation or hidden external dependency.
An expected unknown under deliberate evidence loss must be visible. An
unexplained unknown in a required success case fails the gate.

If the integrated engine loses its cost advantage in matched measurements,
reconsider the value of maintaining a custom runtime before broadening scope.
No memory percentage alone qualifies the design for production.

## Outcome

Open for review. See the [package qualification](../../packaging/deb/RESULTS.md)
and [release notes](../../packaging/deb/NOTES.md) for the actual scope of
v0.1.0-alpha.1. [ADR 0031](0031-linux-alpha-package.md) covers the second
amd64 distribution. No follow-up stage or release is authorized here.
