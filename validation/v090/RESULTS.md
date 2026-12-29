# Public image admission · guest results

Two isolated deployments ran the [same trial](trial.py) on Debian 13
amd64 with identical binaries and different policy files. Neither
deployment had an OCI admission inventory. Only the external harness knew
the expected platform digests before pulling.

| Artifact | SHA-256 prefix |
| --- | --- |
| Engine | `951e5bd821442edc` |
| CLI | `deb9fe7fc6326c06` |
| Importer | `4792eb3c101e0d1b` |
| Trial | `ac697eb213b0b009` |
| Public policy | `e3af078b902d8684` |
| Restricted policy | `fd699006b3e1cdd0` |

## Registry phase

| Policy | Remote selector | Selected Linux amd64 digest prefix | Verified pulls |
| --- | --- | --- | --- |
| Public | alpine:latest | `4982316723c12420` | 2 |
| Public | alpine:3.22 | `9db2934886712d87` | 1 |
| Public | busybox:1.37.0-musl | `47e8a8e752c64dd4` | 1 |
| Restricted | hello-world by platform digest | `d1a8d0a4eeb63aff` | 2 |

The importer used temporary HTTPS access under UID 65531 with DNS blocked
in the guest. The full firewall hash matched its baseline after each
window. No workload ran while access was enabled. The restricted policy
refused the bare alias, a tag and a different repository with the same
requested digest. Invalid paths, URLs and selectors were refused.

## Offline execution

Both controllers recovered their images without registry access. Offline
pulls failed visibly and did not change the inspected content. The public
policy rejected an omitted command, an unknown executable and attempts to
request network or volume attachments. The restricted policy refused a
command override and executed the platform-pinned default.

| Invocation | Observation | Application exit |
| --- | --- | --- |
| Alpine echo | Literal `$(id) a b --json` | 0 |
| BusyBox printf | `new/command` | 0 |
| Alpine 3.22 sh -c | `uid=65532` | 37 |
| Alpine uname | `x86_64` | 0 |
| Alpine interactive sh | Private PTY, resize, Ctrl+C and explicit exit | 42 |
| Alpine 3.22 sleep | Receipt replay, key conflict and removal blocked while active | 0 |
| hello-world default | Expected greeting | 0 |

Live checks observed the workload identity, read-only root, seccomp, zero
effective capabilities, no new privileges and a separate network namespace
with at most loopback. All seven attempts resolved and cleaned up. The
harness retired every image and verified historical revisions after a
second controller restart. Both SQLite integrity checks returned `ok`.
The final audit found no active trial units or workload processes.

## Verification scope

49 workspace Rust tests and 11 historical alpha tests passed in the guest.
The build host passed 16 importer tests, formatting, Clippy with warnings
denied, Ruff and the historical catalog check. The counts describe distinct
tests. Repeating the same binaries for the second policy does not increase
the count.

The live downloads used official repositories. Namespaced repositories
and Docker schema 2 selection were covered with offline test inputs.
The experiment did not exercise a live tag change, verify publisher
signatures, benchmark registry throughput or test arbitrary third-party
code. The results apply to the [documented limits](README.md#scope-and-failure-behavior).
