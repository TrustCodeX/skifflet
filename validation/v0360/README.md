# First run from an empty Docker context

**Linux 0.36.0-dev.1** · [ADR 0074](../../docs/adr/0074-automatic-pull-on-miss.md) · [Operator guide](../../packaging/v0360/README.md)

The unmodified Docker CLI 29.9.3 used one private context and one
controller on Debian 13 amd64. No Docker daemon ran. The selected login
ran Docker without sudo. Only the operator could apply or revoke policy.

## What happened

The store started empty. Each of the following commands triggered its
own download and executed without a separate pull, service change or grant
update between download and start. These are the cold commands from the
[harness](trial.py), shown with the private context already selected.

```sh
docker run --name calc --cpus 0.25 --memory 32m --pids-limit 12 alpine:3.22 sh -c 'echo $((17*19))'
docker run --name literal busybox@sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a printf '%s|%s' 'hello world' '$HOME'
```

| Check | Observation |
| --- | --- |
| Missing image with no grant | The request failed and the inventory stayed empty. Validation alone did not activate policy. |
| Before HTTPS | A duplicate binding was rejected without changing the active grant. Cold `--pull=never`, a separate explicit pull, unapproved selectors, excessive arguments or resources and an environment override all failed. No job or image remained. |
| Alpine tag | The first run returned `323`. Inspect reported the requested 250 milli-CPUs, 32 MiB and 12 tasks. Only the selected Alpine revision was present. |
| BusyBox digest | The second run returned `hello world\|$HOME`. Inspect reported inherited limits of 500 milli-CPUs, 48 MiB and 16 tasks. Both revisions were present. |
| After restoration | Removing all import authority still allowed both cached images to run `id`. A separate cached run with `--pull=never` also returned `uid=65532 gid=65532`. |
| Revocation | A previously created job could no longer start. It remained created and could be removed. A cached image alone granted no execution authority. |

Independent review on another machine selected each Linux amd64 platform
descriptor from the official index and verified the size and SHA-256 of
the manifest. Both native inventory digests matched.

| Reviewed image | Manifest digest |
| --- | --- |
| Alpine 3.22 | `sha256:9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63` |
| BusyBox 1.37.0-musl | `sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a` |

The cold phase, including inspection and removal, took about six seconds
in this guest. This is a single functional observation. Only UID 65531
could initiate HTTPS to the reviewed Hub addresses during the window.
The temporary address set had a 115-second expiry and separate cleanup
timer. The guest did not use DNS. The full firewall ruleset hash matched
its baseline before the warm tests and at the final audit.

The inspected jobs used 65532:65532, read-only roots and network mode
none. No host data, credentials, ports or volumes were used. All six
objects were retired. The five invocations resolved cleanly with no
workload cgroups left. The ledger passed its integrity check. The operator
removed trial staging and timers and left the profile locked with both
images cached. The default context continued to report 0.33.0-dev.1.

## Reproduction

1. Prepare a fresh [automatic profile](../../packaging/v0360/README.md).
   Recheck the pins independently. Stage this directory in a root-owned
   path with no untrusted writers. Run from that directory as the selected
   login with noninteractive sudo for the operator controls.
2. With outbound access blocked and no policy active, run
   `sudo systemd-run --unit=skifflet-v0360-guard --collect --on-active=10min /usr/bin/python3 -I "$PWD/guard.py"`
   and `python3 -I -u trial.py before`. The guard is a backup for this
   dedicated trial only. It does not manage network access.
3. Arrange the short UID-scoped window and unconditional firewall cleanup
   described in the guide. Run `timeout -k 2 105 python3 -I -u trial.py cold`.
   Restore the firewall immediately, including on failure. Confirm the
   original rules and no remaining downloader process. Never continue on
   incomplete restoration or an unexpected digest.
4. Run `python3 -I -u trial.py warm` with egress blocked. Check for zero
   jobs and a locked policy before stopping the guard timer. The additional
   cache-only example is in the operator guide. On interruption, revoke
   the trial grant and inspect the dedicated context before cleanup.

The Linux release build, formatting, Clippy with warnings denied and
systemd unit verification passed. The guest passed 124 Rust tests and
19 importer tests. Three packet tests passed on the build host. The
linker ignored a deprecated optimization setting. Expiry, process binding
and ticket invalidation were unit-tested. A synthetic index tested tag
drift before layer access. Live registry testing used only the two
official images. No live tag change, concurrent client stress, active
download revocation or reboot was tested.
