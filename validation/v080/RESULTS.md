# Linux 0.8.0-dev.1 guest results

A fresh Debian 13 amd64 deployment completed both phases of the
[ADR 0046 trial](trial.py). No workload ran during the registry window.

| Check | Observation |
| --- | --- |
| Alpine latest | Cold import and warm refresh selected `4982316723c12420` |
| BusyBox 1.37.0-musl | Cold import and warm refresh selected `47e8a8e752c64dd4` |
| Unknown names | Unreviewed tag, repository path and registry rejected |
| Offline refresh | Both requests failed and both prior inspections stayed identical |
| Arguments | A single string printed `Hello Skifflet`. Splitting it into two arguments was refused |
| Identity and status | BusyBox printed 65532. Alpine false returned 1 |
| Terminal | All three standard descriptors matched the private devpts slave |
| Resize and interrupts | 24 × 80 changed to 31 × 99. Ctrl+C interrupted sleep with status 130 |
| Normal exit | Explicit exit returned 42. Ctrl+D returned 0 |
| Loss of owner | Ctrl+] and forced CLI death both led to collection |
| Relay limits | Excess input and continuous output each terminated the client with an error |
| Isolation | Live shells had UID 65532, zero effective capabilities, no new privileges, seccomp, a read-only root and a separate network namespace with at most loopback |
| Limits | Each shell recorded 64 MiB, 32 tasks and half a CPU. The service reported a ten-minute runtime limit |
| Cleanup | All nine attempts resolved and clean. Both images retired. No active trial units, residual runtime containers or workload cgroups |

The importer used anonymous HTTPS under its own UID. Temporary destination
entries expired after at most 120 seconds and were explicitly removed
before the offline phase. The full firewall hash matched the original
baseline. Network snapshots matched within each phase. SQLite integrity
returned `ok`. The harness checked local terminal restoration on managed
exits and filtered an escape sequence. It inspected the manager deadline
without waiting ten minutes. Tag drift was simulated in an offline unit
test. The live registry served both reviewed digests.

An initial pilot compared a changing firewall expiry countdown and mistook
a resize redraw for command output. The final harness compares stateless
rules within each phase, consumes the redraw and checks the actual command
output. The external firewall comparison still covers the complete ruleset.

## Build and checks

| Artifact | SHA-256 prefix |
| --- | --- |
| Engine | `ac452247c84023a7` |
| CLI | `f375f7fc5569ce66` |
| Importer | `8b598a2f06d599e2` |
| Trial | `98a4c71e5a885936` |
| Policy | `590afeabadcb407c` |

All 45 workspace Rust tests and 11 historical alpha tests passed in the
guest. All 13 importer tests passed on the build host. Formatting, Clippy
with warnings denied, Ruff and the historical catalog build check passed.
The full pins are in [oci.json](oci.json). This evidence covers a private
Linux preview with two reviewed images. It makes no claim about unrestricted
registries, interactive Compose services, Docker API support or a release.
