# Flexible offline grants with the original Docker CLI

**Linux 0.34.0-dev.1** · [ADR 0072](../../docs/adr/0072-flexible-offline-execution.md) · [Installation](../../packaging/v0340/README.md)

The original Docker CLI 29.9.3 negotiated 0.34.0-dev.1 on a separate
private Unix endpoint in Debian 13 amd64. The ordinary login ran Docker
without sudo. The operator used the native API to manage policy and a
read-only helper for live cgroup measurements. No Docker daemon ran.

## Results

| Check | Observed behavior |
| --- | --- |
| Locked installation | Validation alone did not grant execution. A failed update with an unknown repository, unavailable digest, invalid argument count or excessive task limit preserved the entire prior policy. |
| Repository | The Alpine rule admitted a shell calculation returning 5500 and refused Python. Excess arguments, encoded size, environment overrides and requests over each resource limit failed before allocation. |
| Omitted limits | Docker inspect reported 500 milli-CPUs, 48 MiB and 16 tasks from the selected rule. |
| Explicit limits | A foreground shell requested 0.25 CPU, 32 MiB and 12 tasks. Docker inspect reported 250000000 NanoCPUs, 33554432 bytes and 12 tasks. The populated workload cgroup reported `cpu.max=25000 100000`, `memory.max=33554432` and `pids.max=12`. |
| Overlap | A second rule allowed 750 milli-CPUs, 24 MiB and eight tasks. Asking for 750 milli-CPUs with 48 MiB failed. Requesting just 750 milli-CPUs inherited 24 MiB and eight tasks. |
| Policy changes | Reducing memory to 32 MiB blocked start of an existing 48 MiB job. Increasing the ceiling to 64 MiB permitted the original 48 MiB job with unchanged CPU and task limits. |
| Digest and wildcard | A wildcard pinned to Python refused Alpine. Python computed a median of 12. An unpinned wildcard admitted a separate Alpine command and a Python sum of 5050. |
| Revocation | A revoked job failed to start and could be removed. The version 1 identity grant rejected both extra arguments and a smaller explicit memory request. The exact invocation returned UID and GID 65532. |

The first pilot tried to read cgroup membership as the client and hit a
permission error. The final [measurement helper](measure.py) reads only
the active test invocation from the operator side. No file permissions
were relaxed. The full run including overlapping rules retired nine
objects with eight invocations. Across the pilot and both successful
runs all 19 objects were retired and all 17 invocations resolved cleanly.
The ledger passed its integrity check. No workload cgroup, volume, active
trial rule or safety timer remained. The original default context still
selected 0.33.0-dev.1 with only the Alpine identity grant.

## Reproduction

Use the dedicated [guest profile](../../packaging/v0340/README.md) with
only the reviewed Alpine and Python images and a locked, empty ledger.
Stage this directory in a root-owned location that the login can read
but cannot modify. Use a dedicated operator account with passwordless
sudo for the lab controls. Do not grant sudo for user-writable scripts.

```sh
cd /path/to/root-owned/validation/v0340
sudo systemd-run --unit=skifflet-v0340-guard --collect --on-active=8min /usr/bin/python3 -I "$PWD/guard.py"
python3 -I -u trial.py
sudo /opt/skifflet-v0340/skifflet policy show --json
docker --config "$HOME/.docker-skifflet-v0340" --context skifflet-v0340 ps -a
```

Verify locked state and no jobs before stopping the guard timer. On
interruption revoke first, check the trial ledger and remove only identified
test objects through the private context. The guard is a last resort for
this disposable profile. It checks the unit executable before stopping it.

The locked Linux release build, formatting, Clippy with warnings denied
and systemd unit verification passed. The guest passed 118 Rust tests
and 18 offline importer tests using a dynamic account with private
networking and private scratch space. Three packet tests passed on the
build host. The linker reported an ignored deprecated optimization setting.

Only local inventory and bounded foreground execution were exercised.
There were no downloads, mounts, published ports, real data, firewall
changes or reboots. This trial does not qualify unknown image formats,
automatic registry pulls or hostile multi-tenant workloads.
