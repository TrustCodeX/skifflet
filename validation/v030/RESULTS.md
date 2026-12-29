# Local storage trial · 0.3.0-dev.2

Debian 13 amd64, Linux 6.12, cgroup v2 and systemd. Fresh private state,
no swap, no guest reboot. Workloads ran sequentially. The controller limit
remained two jobs with at most one active per image. The [harness](storage.py)
imported the [pinned Alpine manifest](../../crates/engine/images.json),
config and layer offline. No network rule changes were needed.

## Observations

| Check | Result |
| --- | --- |
| Rust validation | 40 workspace tests passed in the guest. Formatting and Clippy passed. Historical catalog and alpha test targets compiled. |
| Registry | Repeated create returned the same object. A symlink, a substituted directory, an invalid label and a stale removal ID were refused. An unrelated object survived removal. |
| Volume reference | Removal conflicted during sleep, after exit and after controller restart. A fresh read after cleanup and a second restart returned `3.23.8`. Replaying the original write after name reuse returned the old invocation and left the new object empty. |
| Private root | All 84 regular image files had identical bytes, distinct inodes and a link count of one in the private copy. Cleanup discarded the tree. A new job could not find the previous file. |
| Read-only access | Both creation probes failed with `Read-only file system`. The bind returned the expected marker. Its bytes, inode and modification time were preserved. A symlink and a different directory with identical content were refused before admission. |
| Isolation | Live sleep jobs showed UID/GID 65532, zero effective capabilities, no new privileges, seccomp filtering and separate mount and network namespaces with at most loopback. Data and input mounts had the requested access, nodev, nosuid and noexec. |
| Cleanup | 12 resolved and clean attempts, 28 receipts, SQLite integrity OK. Zero volume objects, runtime entries, remaining trial units, timers, workload cgroups, guest host mounts under the preview paths or worker/workload processes. The image inspection result matched the initial verified image. |

All jobs recorded a 64 MiB memory limit, 32 tasks and half a CPU. Nine
exited successfully. Three expected negative cases exited with status 1,
including both denied writes and the missing file on a new private root.
The registry, controller and workload units were stopped after validation.
The synthetic input, cached image and private evidence were retained.

## Findings from the pilots

- BusyBox cp required lstat to examine the destination. The copy profile
  allows that call. Other jobs keep their prior rules.
- Attempting to overwrite an existing sentinel returned a file-exists
  error. Testing creation at a fresh name isolated the read-only boundary.
- Startup watchdog timers can briefly outlive the last cleaned job.
  The audit waits up to six seconds for all trial units to disappear.
  It does not reset failed units or force timer removal.

These checks cover [the documented fixed jobs](README.md) on one Linux
guest. Persistence across a guest reboot, production data, concurrent
writers, arbitrary host paths and Docker Compose execution remain untested.
