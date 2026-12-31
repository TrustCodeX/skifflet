# Trusted tag refresh with the original Docker CLI

**Linux 0.37.0-dev.1** · [ADR 0075](../../docs/adr/0075-trusted-repository-tags.md) · [Operator guide](../../packaging/v0370/README.md)

The original Docker CLI 29.9.3 used a separate private Unix context on
Debian 13 amd64. No Docker daemon, guest DNS, registry credentials,
workload network, published ports or volumes were used.

## Observed results

| Request or condition | Observation |
| --- | --- |
| Empty store, ordinary BusyBox run | The client pulled the tag and printed the literal string `hello world\|$HOME`. |
| Explicit pull of Alpine 3.21 | The client reported the reviewed Linux amd64 manifest. |
| Simulated previous binding | With policy revoked and the importer idle, the [fixture](seed.py) added a local 3.22 alias for the verified 3.21 revision. A container was created against that alias before refreshing. |
| `docker run --pull=always` on Alpine 3.22 | A real registry fetch replaced the alias and the new job printed `3.22.8`. Inspect confirmed 250 milli-CPUs, 32 MiB and 12 tasks. |
| Another explicit pull of 3.22 | The same digest came back. Inventory still contained three revisions. |
| Start the earlier container | Its check for a 3.21 release exited zero after the tag had moved. |
| No download authority | Direct pull and forced run failed. The binding stayed intact and no fallback job appeared. Both cached images ran offline and printed `uid=65532 gid=65532`. |
| Revoke before start | Start failed. The object remained created and could be removed. |
| Restart only the new controller | The tag index survived. The offline checks passed again. |

The old binding was synthetic. No upstream tag was changed. The fixture
has no production API and requires a fresh dedicated trial. The operator
independently selected and hashed these manifests before the trial.
They are evidence and test expectations, not runtime pins.

| Public tag | Linux amd64 manifest |
| --- | --- |
| `alpine:3.21` | `sha256:2d8a11041a92082ba21e364dec73559ce44f1de69b60fa68315f6d3774e59117` |
| `alpine:3.22` | `sha256:9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63` |
| `busybox:1.37.0-musl` | `sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a` |

## Reproduction and audit

1. Use the dedicated installation above. Review current digests outside
   the guest before repeating. Stage the scripts as root without untrusted
   writers. Arm [guard.py](guard.py) as a ten-minute systemd timer named
   `skifflet-v0370-guard.timer`. Run [trial.py](trial.py) with Python
   isolation and assertions as the selected login.
2. Run `python3 -I trial.py before` with egress blocked. It checks locked
   admission, atomic rejection of wildcard trust, forbidden sources,
   `--pull=never`, oversized commands, injected environment and limits.
3. Restrict TCP 443 to the importer UID and reviewed Hub addresses with
   an expiring set, established replies and an independent removal timer.
   Run `python3 -I trial.py cold` under a 105-second timeout. Always remove
   the temporary rules immediately. Verify the original ruleset hash
   before continuing. The measured cold phase lasted 13 seconds inside
   a 115-second expiring allowance.
4. Run `python3 -I trial.py warm`, restart only the idle trial controller
   and repeat the warm phase. Confirm revocation, no importer, an empty
   job list, no active trial cgroups and no staging directories. Stop
   the guard timer after successful cleanup.

All nine objects were retired. All seven invocation attempts were
resolved and clean. SQLite integrity passed. The default context stayed
unchanged. The trial retained verified content with the profile locked.
No guest reboot or release was performed.

Formatting and Clippy with warnings denied passed. The Linux guest ran
126 Rust tests and 19 importer tests. Three packet tests passed on the
build host. This trial covers policy-denied refresh, not an interrupted
download or power loss during publication.
