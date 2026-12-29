# Nginx and Redis · Linux 0.6.0-dev.1

The [automated trial](trial.py) passed in a disposable Debian 13 amd64 VM
with a fresh ledger. The guest imported the official Nginx 1.30.9 and
Redis 7.4.12 image content offline. The [pins](../../crates/engine/images.json)
identify the platform manifests and normalized runtime trees.

## Observed behavior

| Generation | Stimulus | Observation |
| --- | --- | --- |
| 1 | Start twice and pause the Redis child | The Redis success marker preceded the first Nginx probe. Both IDs survived repeated up. Redis became unhealthy and recovered on resume without replacement. |
| 1 | Terminate successive Nginx children | The first two failures produced new invocations, each healthy with HTTP 200. Redis kept its identity. The third failure exhausted the budget and withdrew the listener. |
| 2 | Terminate Redis | The project failed, the relay closed and Redis had zero restarts. |
| 3 | Run down twice on a healthy pair | Both services stopped. The second down succeeded with an empty project view. |
| 4 | Use preview, 4mb and on-failure:1 | HTTP returned preview before and after a single recovery. Redis received the smaller limit. The next Nginx failure stopped publication. |

Three altered API requests were rejected before the first start. They
changed the restart policy, site name or health declaration outside the
admitted set. Replaying a request key with new settings conflicted.
An active generation also rejected up and down with mismatched settings.

The test checked the server executables, PID 1 environments, Redis child
environment and external HTTP response. Each service had a read-only
root, private scratch, separate network, PID and mount namespaces, no
default route, UID/GID 65532, zero effective capabilities, no new
privileges and seccomp filtering. Verified cgroup settings were 64 MiB,
32 tasks and half a CPU. Only Nginx published on guest 127.0.0.1:18080.

## Audit

All four generations ended down. Eleven attempts resolved cleanly and
ten mutation receipts completed. SQLite integrity passed. No test service,
watchdog, workload process, service cgroup, runtime entry or listener
remained. Guest interfaces, routes, network namespaces and the firewall
matched the initial snapshot.

The guest ran 39 workspace and 11 historical alpha Rust tests. All passed.
The build host passed 11 importer tests, formatting, Python lint, workspace
Clippy with warnings denied and the historical catalog build check.

## Limits and findings

- The importer checks every descriptor and uncompressed layer digest and
  materializes selected regular files. It supplies a static init and
  explicit arguments. The published image entrypoint scripts do not run.
- Initial pilots exposed blocked TCP socket and positional write calls.
  The server profiles allow TCP on IPv4 and Nginx can write its private
  PID file. Nginx logged a denied optional Linux AIO setup during testing.
  It served the tested page with epoll. No asynchronous file I/O or load
  benchmark was tested.
- Health and restart evidence applies to these profiles only. The trial
  did not establish general Compose or Docker API compatibility, continuous
  application traffic between the servers, Redis durability, recovery
  across reboot or deployment to a package channel.
