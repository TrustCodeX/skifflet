# A sales API and a read-only report from the terminal

**Linux 0.33.0-dev.1** · [ADR 0071](../../docs/adr/0071-terminal-access-and-policy-administration.md) · [Guest installation](../../packaging/v0330/README.md)

The selected SSH login ran the original Docker CLI 29.9.3 directly on a
Debian 13 amd64 guest. The CLI used the `skifflet` context on a private
Unix socket. Only native administrative operations used sudo. No Docker
daemon, shell alias, privileged Docker launcher or remote registry was
involved.

## Observed behavior

| Operation | Result |
| --- | --- |
| Fresh installation | Both commands resolved under `/usr/local/bin`. The context negotiated server 0.33.0-dev.1. A second installation was refused. |
| Direct access | The login could run Docker commands. Connecting directly to the operator or job socket and using unprivileged policy show or revoke failed. |
| Validate and apply | Validation left admission locked. CLI apply accepted a reviewed local file and stdin. The active digest matched the stored bytes. |
| Invalid changes | Malformed JSON, an unsupported version, an oversized candidate and a different digest all failed. Readback matched the previous policy. |
| Revoked after create | Start failed and the object remained created with no invocation. It could be removed. |
| Resource mismatch | A writable mount for the read-only report was refused before volume allocation. |
| Live revocation | Revoking the policy left the existing HTTP service available. Stop, wait and removal succeeded. |
| Replacement | A different container ID recovered the same volume ID and returned the original totals. |
| Final state | The only active rule allowed foreground `alpine:3.22 id`. The command printed `uid=65532 gid=65532`. Shell and additional argument requests failed. |

The [Python application](sales.py) starts with an empty order file.
It accepts integer amounts in cents. POST requests for 1250, 3499 and
751 each returned 201. Zero returned 400. GET on `/orders` returned
`{"count": 3, "cents": 5500}` both before and after replacement.
After removing the second server, Alpine mounted the same volume
read-only. Its awk report independently returned `orders=3 cents=5500`.

The [trial policy](sales.json) carries the exact Python source as
literal argument lines, along with the report and cleanup commands.
The trial checks the source against the arguments before launch. It
does not mount a host source directory. The example accepts synthetic
requests only. It has no authentication or production durability guarantee.

## Reproduce

Use a new isolated guest with no Docker configuration and no unrelated
work. Follow the [installation procedure](../../packaging/v0330/README.md).
Check local image trees, manifest identities and firewall. Leave admission
locked. Use a root-owned staging directory readable by the selected
login and protected from modification by other users. Copy the four
files `trial.py`, `sales.py`, `sales.json` and `guard.py` into it.

Verify the two services are active, port 18080 is free and the native
inventory is empty. Run the test as the selected login with operator
permission for the native administrative steps. The script uses
`sudo -n` and stops if those permissions are missing. Do not grant
additional sudo privileges for the test.

```sh
docker context show
docker version
docker ps -a
sudo skifflet policy show
sudo skifflet images --json
sudo skifflet volume ls --json
sudo systemd-run --collect --quiet --unit=skifflet-v0330-guard \
  --on-active=12min --timer-property=AccuracySec=1s \
  /usr/bin/python3 -IB "$PWD/guard.py"
python3 -IBu trial.py
```

The [trial](trial.py) checks policy administration, runs the applications
and retires its volume by immutable ID after unlinking its own data.
The independent [guard](guard.py) revokes the deployment grant and
stops only verified trial units after twelve minutes. Use it only on
the dedicated deployment. If interrupted, revoke the active policy and
inspect remaining owners before cleanup. Never reuse a volume by name
without checking its identity.

After a successful run, verify that the demo is the only active rule.
Stop the guard before it revokes that rule. Check for lingering listeners,
units, cgroups and attachments. Preserve the installed services and
context. Revoke the demo too if it has not been authorized to remain.

```sh
sudo skifflet policy show --json
docker ps -a
sudo skifflet volume ls --json
sudo systemctl stop skifflet-v0330-guard.timer
systemctl is-enabled skifflet-v0330 skifflet-v0330-docker
```

## Bounds and audit

The profile allowed at most two offline workloads with UID and GID 65532,
one CPU, 64 MiB, 32 tasks and read-only roots. The HTTP service published
only `127.0.0.1:18080:8080/tcp`. The trial checked the live cgroup limits,
UID, root mount and absence of a default route. One synthetic named volume
was in use at a time. No credentials, shared folders, reboot or firewall
change were needed.

The first install stopped before exposing terminal commands because the
advertised capability differed from the policy wire operation. The names
were aligned and a regression test was added. After the empty pilot was
retired, the full installer ran from scratch. A later HTTP test helper
shadowed the Python HTTP module. That pilot had received no orders.
Its empty file and volume were retired before repeating the entire
corrected test.

Across the CLI smoke test, pilot and complete run, ten objects were
retired. Two revoked objects never started. All eight invocations had
clean exits and matching history rows. SQLite integrity and foreign key
checks passed. No jobs, workload units, cgroups, guard timers, volumes,
HTTP listeners or temporary deployment copies remained. The controller
and adapter stayed active and enabled. The earlier installations retained
their original policies.

The guest passed 114 Rust tests and 18 importer tests. Three resolver
packet tests passed on the build host. Formatting, release Clippy with
warnings denied and systemd unit verification passed. The cross-linker
ignored a deprecated optimization flag.
