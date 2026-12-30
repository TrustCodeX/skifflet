# Compose interoperability review · input baseline

On 2026-12-30 we inspected the existing [shop project](../v0200/shop.yaml)
before designing the [Linux reference trial](../../docs/adr/0059-compose-reference-trial.md).
This comparison covers the CLI configuration output only. Neither command
starts a project. No daemon or API version was negotiated.

| Input | Value |
| --- | --- |
| Skifflet source | `f2d005069d2c80c4c9c6024043fbebb1ca546692` (merged v0.20 tree) |
| Candidate | Skifflet 0.20.0-dev.1, Debian 13.8 amd64 |
| Reference | Docker Compose v5.7.0, macOS |
| Project | `shop.yaml`, SHA-256 `ddb30ef11114eadacaa55cf500c89522cc7f4e6d521caab9ba8d8ce9c8d1e28d` on both hosts |
| Selection | One file, no overrides, project name from YAML |

Run each command on its own host with the same bytes in the working directory.

```sh
docker compose -f shop.yaml config --format json
skifflet compose -f shop.yaml config --format json
```

## Observations

Both returned `shop` with api, cache, db and edge. The service image
references, explicit commands, dependency conditions, health checks,
network memberships and declared loopback mapping matched. The project
volume definition matched. Compare maps by key and preserve list order.

| Field | Skifflet | Docker Compose | Treatment |
| --- | --- | --- | --- |
| API memory | `"96m"` | `"100663296"` | Compare bytes |
| Database memory | `"256m"` | `"268435456"` | Compare bytes |
| Database CPUs | `"1"` | `1` | Compare numeric quantity |
| Cache and edge tmpfs sizes | `1048576` | `"1048576"` | Compare integer bytes |
| Internal networks | Explicit bridge driver | Driver omitted | Preserve as a difference until the runtime driver is inspected |
| Secret declarations | External by key | External with name | Check the resolved name |
| Secret references | Short name | Source and absolute target | Check the destination and delivery independently |

**The project file comparison is partial.** Resource quantities match for
the values shown. Neither output proves resource enforcement, secret
delivery, DNS isolation or readiness.

## Why the reference run needs a shared fixture

The earlier application uses a fixed resolver in nginx.conf, a fixed
Redis listen address and a subnet-specific PostgreSQL grant. Two HTTP
health checks use a helper supplied by the candidate. The experiment
also relies on operator-provided external secrets and omits some
per-service limits. Using those files as-is would confound comparisons
of the engines with assumptions about the test installation.

Record any portable revision under its own hash. Use that exact revision
on both engines. Do not overwrite the original evidence or silently
remove an unsupported option. Native Linux lifecycle behavior and the
original-client adapter are **untested** in this baseline.
