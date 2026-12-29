# OCI Compose trial · Linux 0.12.0-dev.1

The [guest harness](trial.py) ran two different YAML projects with one
build on a disposable Debian 13 amd64 guest. Both used the official Node.js
22 Alpine and Python 3.13 Alpine digests from the [image trial](../v0100/RESULTS.md).
The first published an HTTP API. The second changed both service names,
the consumer command and the network declaration, with no published port.

## Results

| Check | Observation |
| --- | --- |
| Model and inventory | Both plans found the local digests. Including a 64-byte key, the requests occupied 1,554 and 1,414 bytes |
| Server admission | Ten invalid direct API requests created no attempts. Cases included a missing digest, an unsafe mapping and an unauthorized environment key |
| Reservation | A conflicting listener still returned its original response. The provider had not launched |
| Published project | Node.js used sales:7070 to query Python. GET /invoice on guest loopback returned `total=100`. Service-scoped logs included `invoice 100` |
| Reuse | Replaying the original key and issuing another up with a fresh key preserved both invocation IDs |
| Ownership | The controller refused revision changes, a conflicting project, direct stop and removal of an owned invocation and removal of a referenced image |
| Private project | The renamed worker logged `private 100` after reaching ledger by name. Guest port 18080 stayed closed |
| Recovery | Replaying an old down left the new generation reachable. Killing the controller closed the listener. Restart reconciled the lost leases. Replaying the old up left the port closed |
| Fresh generation | A new up after teardown returned `total=100` again. Final down removed the binding |

All four generations started their provider before their consumer.
The guest start and result file timestamps showed reverse exit order
for the three ordinary shutdowns. The controller-loss case stopped both
applications after loss of the network. It did not preserve exit order.

## Bounds and cleanup

Both services ran with read-only roots, UID/GID 65532, no effective
capabilities, no new privileges, seccomp and private namespaces without
default routes. Python had 96 MiB, 0.25 CPU and 16 tasks. Node.js had
192 MiB, 0.75 CPU and 48 tasks. The helper processes ran as UID/GID
65530 after setup. Temporary importer access had an 80-second expiry.
It was removed before the application phase.

The final audit found eight clean invocations with main-process exit code
zero, four generations down, five successful up receipts and five successful
down receipts. No receipt was pending. SQLite integrity returned `ok`.
No trial images, runtime entries, listeners, services or workload cgroups
remained. Guest links, routes, network namespaces and firewall matched
their baseline. The private ledger was preserved.

The guest passed 56 workspace and 11 historical Rust tests. The build host
passed 21 Python tests, formatting, Clippy, Ruff and the historical catalog
build check. The trial did not compare a Docker daemon, test production
load or establish support for arbitrary Compose files.
