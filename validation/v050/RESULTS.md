# Compose counter trial · Linux 0.5.0-dev.1

The [automated trial](trial.py) passed on a disposable Debian 13 amd64
VM. A guest HTTP client talked to web through a loopback relay. Web read
and updated a counter through db over the isolated network. The engine
used the pinned Alpine manifest, config and layer from offline storage.

## What survived each operation

| Generation | Guest HTTP observations | Lifecycle evidence |
| --- | --- | --- |
| First | GET 0, POST 1, POST 2, GET 2 | Repeating up preserved both invocation and instance IDs. Logs attributed the increment to web and the commit to db. Web finished before db on down. A second down succeeded. |
| Second | GET 2, POST 3 | Fresh invocations reused the volume. Replaying the first down receipt left this pair intact. Killing the controller withdrew the listener. |
| Third | GET 3, POST 4, GET 4 | After controller restart the failed generation required explicit down. A fresh up recovered 3. The retained file contained 4 after the final down. |

## Rejection and isolation checks

- A missing image, a foreign volume named counter_data and an occupied
  port prevented launch. The foreign identity and original listener
  remained usable. No workload attempt was recorded in preflight.
- A direct API client changed the publication address to 0.0.0.0.
  The controller rejected both up and down for the modified project.
  A competing up during startup conflicted. The CLI resumed the
  pending request using its original key.
- The guest saw only 127.0.0.1:18080 for web and no database listener
  on 7070. Both workloads used distinct private network namespaces
  without default routes. Each ran as UID/GID 65532 with zero effective
  capabilities, no new privileges, seccomp filtering, a read-only root,
  64 MiB of memory, 32 tasks and half a CPU. Only db mounted /data.
- Removing the active volume failed. A separate volume and the cached
  image kept their identities. The harness removed its own test volumes
  explicitly after checking the retained value.

## Final audit

SQLite integrity passed. All three generations ended down with one
volume identity and one revision. All six attempts resolved cleanly.
Eight project receipts completed successfully, four for each mutation.
The trial left no service, watchdog, test UID process, runtime entry,
service cgroup or published socket. Network namespaces, guest links,
routes and firewall rules matched the initial snapshot.

The VM ran 36 workspace tests and 11 historical alpha tests, all passing.
Formatting, workspace Clippy with warnings denied, Python lint and the
historical catalog build check passed on the build host.

## Scope

This is a single reviewed two-service application. The trial did not
exercise arbitrary Compose files, Docker API interoperability, scaling,
live log following, automatic failover, concurrent HTTP writers, guest
reboot or power loss during a write. A controller interruption after an
acknowledged commit required explicit operator recovery. The trial
produced no release or package update.
