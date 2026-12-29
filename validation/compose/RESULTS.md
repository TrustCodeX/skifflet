# Linux 0.2.0-dev.4 · Combined CLI and engine validation

The [OCI trial](../v020/trial.py) ran again on Debian 13 amd64 with the
CLI, engine and static init from the combined workspace. A new deployment
and ledger kept earlier measurements independent. This record concerns
one final run. Earlier pilot and inventory runs are excluded.

## Observations

| Check | Result |
| --- | --- |
| Compiled tests | 12 CLI, 2 client, 9 engine and 11 historical alpha tests passed on the guest. The build host passed 31 Python tests across the engine and stages 9 and 10. Workspace formatting and Clippy passed. |
| Registry | Started empty. Resolved the three reviewed tags. Coalesced equivalent pulls, rejected conflicting policies and removal during pull. Removed and imported the layered root again. |
| Offline boundary | Restored the original firewall ruleset before running any workload. The controller rejected an offline tag refresh and retained the verified local binding. |
| OCI roots | Rejected corrupt manifest and layer bytes. Verified files from all three layers inside the reviewed job. Protected live and stopped references until cleanup. Verified receipt replay after removal. |
| Supervision | Preserved the live instance across controller restart. Three early stops forwarded TERM, collected signal 15 and reported init exit 0. All jobs retained the half-CPU, 64 MiB and 32-task budgets. |
| Inventory | Verified ordered layer sizes and reference state. An exclusive history cursor retained its older entries across later insertions. |
| Compose configuration | All four [configuration comparisons](README.md) matched Docker Compose v5.7.0 with structural JSON equality. No Docker daemon was required in the guest. |
| Read-only review | The offline counter plan identified six db and seven web blocker entries. Local review failed while the engine was stopped. After startup the CLI verified three references against the two images left in the cache. |
| Consumer analysis | Reported the direct healthy dependency and a two-hop required path. The reverse direction had no declared path. Runtime impact stayed unknown. |
| Final audit | Eight resolved and cleaned attempts, nineteen receipts, two cached images, SQLite integrity OK. No residual trial services, timers, workload processes or cgroups. The temporary name file was removed and the ruleset hash matched baseline. |

## Build identity

| Executable | SHA-256 |
| --- | --- |
| CLI | `bc1f1e85e971b400c1d57e3def269156d3aa0707f205813da58b1eccb03113e4` |
| Engine | `af1b3467eca978d611e602511bac9d5afbed9cca70a2043b3e90a88972c37654` |
| Static init | `3e5f9cd4ea04ab8b49d1634ccc7b6cc88e9a9e3ca1dfa60476fc9fa48d9d7100` |

The [earlier dev.4 observation](../v020/RESULTS-dev4.md) predates CLI
package separation. The controller binds the deployment to its lockfile.
Never substitute these binaries into the earlier ledger.

The Compose checks exercise normalization, read-only planning and declared
startup impact. All workload starts used the native reviewed profiles.
No project lifecycle, network reachability, volume durability, published
port, live caller telemetry, adapter, reboot or release was tested here.
