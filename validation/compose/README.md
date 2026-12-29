# Compose configuration preview

This is a partial implementation of [ADR 0025](../../docs/adr/0025-compose-compatibility.md).
The Rust CLI reads one explicit, regular file (up to 64 KiB) as the caller.
Run the command without elevated privileges. Neither the engine nor a registry
is needed. No environment files, host resources or project services are loaded.

```sh
cargo build --locked --release -p skifflet-cli
target/release/skifflet compose -f validation/compose/compose.yaml config --format json
cargo test --locked --release -p skifflet-cli
```

## Profile

Use an explicit lowercase project name or the `-p PROJECT` override before
`-f`. A project contains 1 to 32 named services with literal images. Command
and entrypoint use argument arrays. Both forms of `depends_on` support
existing services with started, healthy or successfully completed conditions.
Dependencies must exist and the graph must be acyclic.

The reader normalizes the implicit project network or `network_mode: none`,
named volumes, short and long volume syntax,
and single TCP or UDP port declarations with optional IPv4 host addresses.
Healthchecks accept a literal `CMD` array. None of those declarations
authorizes creation of a resource or execution of a probe. Bind mounts,
custom volume drivers, explicit network definitions, port ranges, shell probes
and custom healthcheck timers remain unsupported.

There is no implicit file search, interpolation, include, YAML merge,
anchor expansion, shell string splitting or secret loading. Unsupported
fields fail closed. An accepted configuration does not establish that
the engine can run its image or command. No project operation starts
workloads. Use a fresh guest for every engine build. The lockfile belongs
to the engine deployment identity even when only CLI dependencies change.

## Observation

The build host ran Docker Compose v5.7.0 on [the public fixture](compose.yaml)
and recorded [the reference JSON](expected.json) with this command.

```sh
docker compose --env-file /dev/null -f validation/compose/compose.yaml config --format json
```

On Debian 13 amd64 the CLI produced structurally equal JSON with the engine
stopped for these Docker Compose v5.7.0 comparisons.

| Input | Checks |
| --- | --- |
| [Three jobs](compose.yaml) | Argument lists and both dependency forms |
| [ADR 0025 counter](counter.yaml) | Loopback port, default network, volume, healthcheck and healthy dependency |
| Same counter with `-p counter2` | Project, volume and network names follow the override |
| [Resource forms](declarations.yaml) | Short and long syntax, TCP, UDP, read-only mount and unused volume omission |
| [Storage references](storage.yaml) | Local driver, external names, read-only readers and copy suppression |
| Same storage project with `-p lab` | Only the default scoped name changes |

The guest tests include invalid keys, cycles, undefined volumes,
unsupported ports and bind paths. The YAML dependency belongs to the
CLI only. The engine remains offline and does not implement the declared
resource behavior. See the [conformance criteria](../../docs/adr/0038-docker-conformance.md).

## Review requirements before execution

```sh
skifflet compose -f validation/compose/counter.yaml plan
skifflet compose -f validation/compose/compose.yaml plan --local
```

`plan` reads the project and reviewed pins without a running engine.
`--local` additionally requires an authorized operator on the private
socket. It asks for a single verified inventory snapshot and fails if the
engine is unavailable. Run it only with a trusted input file. It never
pulls, starts, reserves, probes or deletes anything. An offline candidate
digest describes the expected image. Only a matching local tag or digest,
tree and platform can produce a verified local hit.

The report gives a deterministic dependency order, reverse shutdown order,
requested conditions and field-specific blockers. A missing required
predecessor capability propagates to its dependents. It keeps an unknown
inventory distinct from a missing or mismatched entry. The command exits
successfully when it produces a report, including one with blockers.
For the review examples here, `execution_supported` stays false.
The [server profile](../v060/README.md) and [counter](../v050/compose.yaml)
have separate execution contracts. No assessment reserves a replica slot,
proves service health, implements project reconciliation or grants startup.

### Guest check

The CLI ran as a regular user for offline review. The counter example gave
six blocker entries for db and seven for web, including required propagation.
A local plan failed with the controller stopped. With the reviewed dev.4
controller running offline, the CLI verified all three service references
in one request. The order was greeting, identity, release. After shutdown,
the guest ledger still held eight cleaned attempts and nineteen receipts,
and both images remained. All nine CLI tests passed.

## Explain startup impact by consumer

```sh
skifflet compose -f validation/compose/counter.yaml impact db --from web
skifflet compose -f validation/compose/compose.yaml impact greeting
```

The question is what could start in a fresh project if the target could
never start. With no consumer filter, every other service receives one
row. The CLI counts dependency paths in topological order. It reports
one witness chain with the condition and required flag for each step.

| Startup classification | Interpretation |
| --- | --- |
| `blocked_start` | At least one all-required chain reaches the failed target. A required witness takes precedence over shorter optional paths. |
| `optional_path` | Every path to the target crosses an optional edge. The declarations alone do not force a block. |
| `no_declared_path` | No startup path reaches the target. Undeclared dependencies could still exist. |

A condition on another service concerns startup. The report always keeps
`runtime_impact` unknown. It has no observations of a running caller,
its route, replicas, authorization or fallback behavior. See the separate
[consumer evidence model](../../docs/adr/0009-consumer-reachability-and-impact.md).
The command does not use the socket, execute a probe or change a workload.

On the guest, web required a healthy db. The release job depended on
identity starting and greeting completing successfully. The reverse
query had no declared path. Tests covered multiple paths, optional edges,
unknown targets and a 32-service graph with 1,073,741,824 distinct
required paths between the selected endpoints. The last case returned
one direct witness without enumerating those paths.

## Review storage without accessing host data

```sh
skifflet compose -p lab -f validation/compose/storage.yaml config --volumes
skifflet compose -p lab -f validation/compose/storage.yaml plan
```

The first command prints the referenced Compose keys in alphabetical order.
Unused declarations are omitted. The optional `--json` flag returns an
array. The plan groups consumers by the effective name after applying the
project override. Here `data` becomes `lab_data`, while `operator-reports`,
`archive` and `shared-backup` retain their names. The plan shows which
services request writes, the target within each service, read-only flags
and whether initial population is suppressed with `nocopy`.

Multiple keys for the same name, a mix of external and project declarations,
and multiple potential writers are separate warnings. Writers are counted
by service. The graph comes entirely from the declaration. The CLI cannot
establish object ownership, existence, permissions or the contents of a
volume. Even `plan --local` only queries the image inventory. Mounts remain
blocked in the execution review.

The Linux CLI passed 15 tests with the controller stopped. The build host
compared all six fixture/override combinations with Docker Compose v5.7.0.
The Debian guest matched each reference JSON object and the set of volume
keys for each input. Docker's line order is excluded from the key comparison.
No named volume, mount, container or host directory was created by the
Compose operations.
