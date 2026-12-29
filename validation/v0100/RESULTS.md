# Application image trial · Linux 0.10.0-dev.1

Two offline applications independently computed the same invoice total on a
Debian 13 amd64 guest. Both ran at the same time with different cgroup v2
limits. All three invocations, including a foreground CLI check, exited
with code zero. See the [reproduction steps](README.md) and [checks](trial.py).

## Inputs and isolation

The operator reviewed the official Linux amd64 manifests independently
before pulling them. The importer rejected a tag under the digest-only
[policy](hub.json). Both pulls started from an empty store.

| Alpine image | Platform manifest SHA-256 | Layers | Compressed layer bytes |
| --- | --- | ---: | ---: |
| Node.js 22 | `b68355f52e69a1401b0dfa53f8655f4fe906cf92729e6a5a4b25966de109c975` | 4 | 61,542,661 |
| Python 3.13 | `8f4d8ec8d5b2dfa4e337d6d8daf296a1f71203635ba2a1986873e3f617ec8391` | 4 | 16,975,414 |

The unprivileged importer shared a 2 GiB service budget with the controller.
Temporary HTTPS rules restricted egress to the importer UID and registry
destinations with a 120-second expiry. The guest used no DNS. The operator
verified the original firewall digest before starting the workloads and
again after cleanup. The two jobs used separate network namespaces, UID
65532 and read-only roots with no host shares or credentials.

## Live observations

| Job | cpu.max | memory.max in bytes | pids.max | Captured output |
| --- | --- | ---: | ---: | --- |
| JavaScript JSON reduction | `75000 100000` | 201326592 | 48 | `invoice-js:100` |
| Python in-memory SQLite query | `25000 100000` | 100663296 | 16 | `invoice-db 100 C.utf8` |

Each job processed two units at 35 and three at 10. The harness compared
the live cgroup files with the recorded limits, matched the live executable
to its image inode and checked each requested assignment in the process
environment. Inspection exposed override names only. The private ledger
retains values, so the examples use synthetic data exclusively.

Node.js started through the original `/usr/local/bin/docker-entrypoint.sh`.
The image's `/bin/sh` resolved to BusyBox. The harness confirmed the recorded
script, interpreter and handoff, then observed Node.js as the live main
process. Python ran directly and received exactly one overridden LANG value.

An initial pilot exited successfully but lost Node.js console output.
Direct writes reached the journal. Allowing descriptor queries through
`getsockopt` and `getsockname` on standard output and error fixed the
console path while socket creation remained blocked. A fresh trial then
verified both log lines above.

## Admission and recovery

- Six direct API requests failed before admission. They exceeded memory,
  CPU or task limits, assigned PATH or an unlisted name, or repeated REPORT.
- Replaying the Node.js request returned the same receipt. Changing its
  memory limit or REPORT value under the same key returned a conflict.
- A foreground Python invocation printed `cli` with a 128 MiB memory limit,
  half a CPU and 32 tasks.
- After image removal and an offline controller restart, all three clean
  attempts retained their memory settings. SQLite integrity returned
  `ok`. No trial images, runtime entries, workload cgroups or active
  services remained. The guest network snapshot matched its baseline.

The build checks passed 52 workspace tests, 11 legacy Rust tests and 18
importer tests. Formatting, Clippy with warnings denied, Ruff and the
legacy catalog check passed. This trial covers two specific manifests
and one script handoff. It does not establish support for arbitrary
interpreter chains, secret injection, sustained load or every image up
to the configured ceilings.
