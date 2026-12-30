# Billing API guest report

**Passed** on a disposable Debian 13 amd64 VM. A private PostgreSQL 16
Alpine database served a Rust API through psql. The only published
endpoint was guest loopback TCP port 18080. Both services used the
[platform digest](compose.yaml) from the previous trial.

## Transactions and health

| Observation | Result |
| --- | --- |
| First database startup | Database running without positive health, web held |
| Both healthy | Web could query PostgreSQL with its passfile. The same SELECT without a passfile failed |
| GET, POST, GET | 0 cents, invoice ID 1, 100 cents |
| Pause only the API process | Two missed executable checks, unhealthy |
| Resume the same process | Healthy with the same invocation ID |
| Down and fresh up | New project generation, same volume ID, 100 cents |
| POST, GET | Invoice ID 2, 200 cents |
| Final down | Four collected invocations, no pending receipts, SQLite integrity check passed |

Both generations returned the public site name from the selected file.
Replaying each up request returned its original receipt. The HTTP check
performed a database query. The database readiness check alone does not
prove authentication.

## Isolation and credential audit

The [harness](trial.py) submitted nine invalid models directly to the
Unix API. These covered root and mismatched identities, reversed secret
grants, a replacement command, an unapproved probe, a missing dependency,
an unauthorized environment key and a writable root. Missing credentials,
an extra directory entry and a group-readable file also failed before
volume creation.

Both services had separate IPC, mount, PID and network namespaces,
no default IPv4 or IPv6 route and no effective capabilities. Seccomp
and no-new-privileges were active. The database had 1 CPU, 256 MiB
and 64 tasks. The API had 0.5 CPU, 96 MiB and 16 tasks. Each saw only
its own mode 0400 file through a read-only, nodev, noexec, nosuid bind.

The literal synthetic password was absent from the sampled process
arguments and environments, configuration, plan, inspection responses,
Compose ps and logs, ledger files and service journal checked by the
harness. The files were removed after use. Sampling cannot establish
that arbitrary programs will never disclose a credential. The retained
private PostgreSQL cluster contains authentication state.

## Reproduction and cleanup

The import verified ten layers totaling 119,000,345 compressed bytes.
The firewall returned to its original digest before execution. The final
offline run reused a private copy of the verified image after the pilot,
with fresh controller state and the reviewed application digest. Regular
image file hashes matched before and after the test. Volume removal used
the verified ID after archiving the stopped cluster. No active workloads,
published sockets, trial units or network changes remained.

The final run passed 77 Rust tests on Linux including 11 alpha regression
tests. The build host passed 21 Python tests, formatting, Clippy with
warnings denied, the catalog build check and Ruff. The example used
rustc 1.100.0. No package or release changed.

| Binary | SHA-256 |
| --- | --- |
| skifflet | `4bf4b3086233abbc6f496020560aa8777045f737962304589543b9f385d22657` |
| skifflet-engine | `a2abf80d3c3a1dc0622ddd9aecb252393f3ff76859059076c6f5392d157be9b5` |
| skifflet-init | `604beb167d17536614f5e3eac4eac3ee8566367e078540b528c43373ad706a1f` |
| skifflet-net | `ef16c3b8c0588bb09873db851ec0d11b8347edf57be8f027660dbfce89819d03` |
| skifflet-app | `551d51bcd06b6c07f652d79cdb42e7488c5a967842369c94018adf69f643fdd3` |
