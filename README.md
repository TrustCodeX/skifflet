# Skifflet

**Can systemd supervise a Linux container without a resident shim and preserve
its logs and exit status while the engine is offline?**

Skifflet explores that question with a proposed Rust engine, Youki's
`libcontainer` and systemd. The name comes from *skiff*, a small, light boat.

**Design stage** · [Architecture decisions](docs/adr/README.md) · [Contributing](CONTRIBUTING.md) · [Apache-2.0](LICENSE)

This repository contains the design only. There is no executable, release
or performance result yet.

## The proposed startup path

```mermaid
flowchart TD
    E[Skifflet controller] -->|Requests a service| S[systemd]
    S -->|Starts| L[Temporary Rust launcher]
    L -->|Creates via libcontainer| W[OCI workload]
    S -.->|Supervises after handoff| W
    W -->|stdout and stderr| J[journald]
```

The launcher would exit after handing supervision to systemd. The controller
could then go offline without owning a pipe or a child process that the
workload needs. The dotted line is the central hypothesis.

## The case that decides it

Start a short job. Stop the controller. Let the job exit with code 42.
Bring the controller back after the transient service has disappeared.

Can it still identify the exact invocation, recover **42** once, show its
last log line and clean up without starting a duplicate? A missing result
would rule out the proposed handoff even if it saved memory.

Read [the supervision proposal](docs/adr/0004-supervision.md), follow
[the recovery path](docs/adr/0005-recovery.md), then review
[the failure tests and measurement plan](docs/adr/0007-evaluation.md).

## Scope

The first proposed experiment uses a prepared OCI bundle on one disposable
Linux VM. It keeps registries, image builds, networking between containers
and orchestration out of the critical test. The
[decision index](docs/adr/README.md) separates project policy from open
technical questions.

## License

Skifflet is open source under the [Apache License 2.0](LICENSE).
