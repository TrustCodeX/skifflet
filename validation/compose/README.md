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

The project must have a lowercase name and 1 to 32 named services. Each
service must declare a literal image, read-only root, no network and
`pull_policy: never`. Command and entrypoint use argument arrays.
Both forms of `depends_on` support required services, explicit optional
edges to existing services and started or successfully completed conditions.
Dependencies must exist and the graph must be acyclic.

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

On Debian 13 amd64 the Linux CLI returned a structurally equal JSON object
for all three services with the engine stopped. Three tests covered the
reference, rejected inputs and redaction. Negative cases included a cycle,
an unknown dependency, duplicate keys, multiple documents, host network,
an include, interpolation and oversized input. Workspace Clippy passed.
The engine dependency tree excludes the YAML parser.

This comparison covers a single file and command. The general project
lifecycle, networking, volume persistence and Docker client adapter are
outside the result. See the [conformance criteria](../../docs/adr/0038-docker-conformance.md).
