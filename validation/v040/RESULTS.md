# Linux network validation · 0.4.0-dev.1

The [trial](trial.py) ran on Debian 13 amd64, Linux 6.12 with systemd
and cgroup v2. All 33 workspace and 11 historical alpha tests passed.
Formatting, Clippy, Python lint and the historical catalog build check
passed. The final run used a fresh ledger, four web generations, four
client jobs and one ordinary Alpine job.

| Case | Observed result |
| --- | --- |
| Policy and collision | Wildcard, alternate target, IPv6 and client publication requests were rejected. The reserved guest port conflicted with an existing test listener. That listener still answered. |
| Private web | A real DNS A query returned 10.42.0.2, an unknown name returned NXDOMAIN and web:8080 returned HTTP 200 with the expected invocation. Guest loopback refused connections. |
| Published web | Only 127.0.0.1:18080 listened on the guest. GET / returned the serving invocation. An unrelated path received no response body. |
| Replacement | All four clients resolved web afresh and verified the matching generation. Replaying a prior submission and removing an old job left the replacement reachable. |
| Controller loss | Killing the controller withdrew the listener. Reconciliation after restart stopped the surviving server. Replaying its request did not recreate publication. A fresh request and a new client succeeded. |
| Isolation | The bridge, both endpoints and guest used four distinct network namespaces. The two containers had distinct PID and mount namespaces. Setup rejected unexpected interfaces and default routes. The helper ran as UID 65530 without effective capabilities. |
| Cleanup | Nine clean, resolved attempts, 21 receipts, SQLite integrity OK and unchanged image inspection. No trial processes, listeners, runtime entries, cgroups, units or timers remained. Interface, route, network namespace and firewall snapshots matched the baseline. |

Each workload recorded 64 MiB, 32 tasks and half a CPU. Web jobs ran as
UID/GID 65532 with seccomp, no effective capabilities and no new privileges.
The ordinary job printed 65532. Verified Alpine content and private trial
evidence were retained.

This is a single-host experiment with fixed Rust workloads added to a
read-only Alpine root. It exercises DNS packets and an HTTP relay, with
no general resolver integration or unrestricted port forwarding. It does
not validate Compose execution, cross-host traffic, Mac forwarding, a
public listener, outbound connectivity or recovery across guest reboot.
