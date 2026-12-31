# Offline image management with Docker CLI 29.9.3

**Linux 0.38.0-dev.1** · [ADR 0076](../../docs/adr/0076-offline-image-management.md) · [Operator guide](../../packaging/v0380/README.md)

## Setup

The unmodified Linux amd64 client connected to the new private context
on Debian 13. There was no Docker daemon. The test used independent
copies of the [three verified manifests](../v0370/README.md). Only the
Alpine 3.21 copy started without a tag. The original inventory and tag
index hashes matched before and after testing.

An initial installation referenced an obsolete hosts-file mount and
systemd rejected it before startup. The corrected unit started from fresh
state with a private network namespace and only Unix sockets. The guest
firewall hash stayed unchanged. No external downloads, user credentials,
published ports, shared volumes or guest reboots were involved.

## Results

| Operation | Observed behavior |
| --- | --- |
| `docker images` | Two tagged images. Adding `-a` exposed the untagged third image. |
| `docker image inspect` | Tag, full config ID and 12-character ID returned the same Alpine 3.22 record. Repository digest lookup found the untagged revision. Linux amd64, layer diff IDs and compressed bytes matched the store. |
| `docker tag` | Repeating the same alias by short ID was idempotent. The alias survived a controller restart. Conflicting aliases, cross-repository names and a foreign registry failed. |
| `docker rmi` | Both a created container and an exited container protected their images. Forced deletion failed. After removal of the containers, deleting the last BusyBox tag retired its content. Removing only the Alpine alias preserved Alpine 3.22. |
| `docker image prune -f` | Removed only untagged Alpine 3.21. The CLI displayed 3.625 MB of compressed layer bytes. A second pass removed nothing. Broad pruning with `-a` was refused. |
| Policy | With execution alone, tag removal and pruning failed. A separate management-only check created and removed a temporary alias while a run was denied. Locked state still allowed inventory reads. |

The created container started after pruning and exited successfully.
BusyBox returned `uid=65532 gid=65532`. Inspect confirmed a read-only
root, no network and limits of 500 milli-CPUs, 48 MiB and 16 tasks.
Both jobs were retired and both attempts resolved cleanly. SQLite
integrity passed. A second controller restart preserved the final
inventory containing only Alpine 3.22. The grant was revoked and the
default Docker context remained unchanged.

## Repeat the checks

1. Follow the operator guide on a fresh dedicated guest. Review the
   source digests. Stage this directory as root without untrusted writers.
2. Arm [guard.py](guard.py) with a ten-minute systemd timer named
   `skifflet-v0380-guard.timer`. As the selected login run
   `python3 -I trial.py before` with assertions enabled.
3. With no jobs and policy revoked, restart only the new controller.
   Run `python3 -I trial.py lifecycle`. This phase deletes data from
   the disposable copy. Do not run it against a shared store.
4. Restart that idle controller again. Run `python3 -I trial.py after`.
   For the separate maintenance check, apply the minimal policy in
   the operator guide, add an alias to Alpine 3.22, verify that a
   `--pull=never` run is denied, remove the alias and revoke the policy.
5. Confirm empty job and volume lists, clean attempts, original source
   hashes and revoked permissions. Stop the guard timer.

Formatting and Clippy with warnings denied passed. The guest ran 132
Rust tests and 19 importer tests. Three packet tests passed on the
build host. The trial did not exercise power loss during deletion,
registry synchronization, concurrent controllers or physical block accounting.
