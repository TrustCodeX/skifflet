# Private network trial · Linux 0.11.0-dev.1

On a disposable Debian 13 amd64 guest, a Node.js API queried a Python
HTTP service over private DNS. Python computed the invoice total in an
in-memory SQLite database. The [test harness](trial.py) uses the official
Node.js 22 Alpine and Python 3.13 Alpine platform digests from the
[application trial](../v0100/RESULTS.md).

## Observations

| Check | Observed result |
| --- | --- |
| Direct API validation | Eight invalid requests refused without new attempts |
| Existing listener | Publication conflicted and the original listener still returned its own response |
| Private traffic | Node.js logged `private 100` from sales and `ENOTFOUND` for a missing label while guest port 18080 was closed |
| Publication | The only guest listener on port 18080 was 127.0.0.1. GET /invoice returned `total=100` |
| Replay | Identical inputs returned the original invocation. Changing the name or removing the mapping conflicted |
| Withdrawal | After stopping sales the API still accepted requests and reported `ENOTFOUND` |
| Replacement | A new sales invocation restored `total=100` in the same generation. A late removal against its predecessor left it reachable |
| Controller loss | The listener closed. Restart reconciled both jobs and replay of the old receipt left the port closed |
| New generation | A fresh service pair reused the loopback port and returned `total=100` |

The API exposes the lookup error in the response body for this diagnostic
trial. HTTP status alone would miss the interruption.

## Isolation and cleanup

The service pair used different network, mount and PID namespaces. The
bridge, both workload network namespaces and the initial guest network
namespace were distinct. Each service had only loopback and eth0, no
IPv4 or IPv6 default route, a read-only root, UID/GID 65532, seccomp,
no new privileges and zero effective capabilities. The resolver and
endpoint helpers ran as UID/GID 65530 after setup. Each workload had
half a CPU and 32 tasks. Memory was 192 MiB for Node.js and 96 MiB
for Python. The controller and importer shared a 2 GiB budget.

The final six invocations exited with main-process code zero. The
read-only ledger audit returned SQLite integrity `ok` and clean
receipts. No active trial services, helper processes, workload cgroups,
image entries, runtime entries or port listeners remained. The guest
link, route and namespace snapshots matched. The firewall digest matched
its original value before application execution and after cleanup.

## Findings during development

An early Node.js HTTP request failed with `getaddrinfo EPERM` while
explicit IPv4 worked. Returning EAFNOSUPPORT for IPv6 socket probes
kept IPv6 disabled and allowed the default HTTP client to resolve sales.
A later harness run encountered a short-lived controller child that
exited between reading cgroup membership and checking its UID. The
harness now skips vanished entries while still requiring the exact
number and identity of persistent helpers. The final offline run reused
the verified images and binaries after checking the four prior attempts
were clean. It used fresh request keys.

The Linux guest passed 54 workspace and 11 legacy Rust tests. The build
host passed 18 importer and three resolver tests, formatting, Clippy,
Ruff and the legacy catalog build check. These checks cover one guest
network, two pinned applications and short TCP exchanges. They do not
measure throughput, multi-host routing, Compose compatibility or
external publication.
