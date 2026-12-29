# PostgreSQL billing trial · Linux 0.14.0-dev.1

Run two services from one verified image. The database stores invoices
in one volume and exports the count and total to a second. A psql client
reads [billing.sql](billing.sql) through a read-only bind and records
each start in /work/history. See the [guest results](RESULTS.md).

This is an isolated developer experiment. The [example](compose.yaml)
uses trust authentication and runs SQL as a database administrator.
Use only synthetic data and the two reviewed services in a disposable
guest. Never expose this database to other workloads or publish its port.
Every client start deliberately inserts another invoice. This example
does not provide idempotent billing.

## Run manually

Use the matching Linux amd64 CLI and offline controller after the setup
below. Run from the directory containing compose.yaml. Keep manual and
automated trials in separate fresh deployments.

```sh
skifflet compose -f compose.yaml plan --local
skifflet compose up -d
skifflet compose ps --json
skifflet compose logs billing
skifflet volume ls
skifflet compose down
skifflet compose up -d
skifflet compose logs billing
skifflet compose down
```

Allow time for initdb and the first transaction. The client waits for
pg_isready, submits the SQL, then sleeps for 180 seconds for inspection.
The first successful run logs committed=100. After down and a fresh up,
the next successful run logs committed=200.

## Storage contract

| Resource | During an automatic retry | On down and fresh up |
| --- | --- | --- |
| billing_database at /data | Same volume and cluster | Same volume and cluster |
| billing_exports at /reports | Same volume, refreshed CSV | Same volume, refreshed CSV |
| /input | Recheck directory, file identity and digest | Detach and revalidate on admission |
| /work | Reattach the same service-private directory | Collect and allocate a fresh directory |

The extended profile requires allow_compose_mounts in addition to the
stateful Compose and private network grants. Up to two project-scoped local
volumes may be attached at /data and /reports. Each is exclusive to one
project, service, UID and target. The controller checks names, object IDs,
devices and inodes. Only empty extended volumes can be removed explicitly
with `skifflet volume rm NAME --id EXPECTED_ID`. Back up application data
before deliberately retiring it. Ordinary down preserves both volumes.

The approved long-form bind maps /srv/skifflet-v0140/input to /input.
It requires read_only and bind.create_host_path set to false. Its root-owned
directory contains one regular file of at most 4096 bytes with a pinned
SHA-256. The engine never creates or deletes the bind source. Arbitrary
host paths, writable binds, shared writers and volume drivers are excluded.

The retained part of the writable layer is /work. Other private root files
and tmpfs contents are per-attempt. The image-declared empty data directory
under /var/lib receives a small disposable tmpfs. The example explicitly
places the durable cluster under /data/pg.

The additional IPC and shell profile requires an exact image digest in
the operator policy. It accepts an explicit /bin/sh entrypoint with -ec,
an explicit non-root user and an image with SIGINT shutdown semantics.
It grants private IPC and local sockets. Only trusted operators should
supply commands. The supervisor forwards shutdown to the child and reaps
it. The image's default setup script is bypassed.

## Reproduce the guest checks

Follow the [private network prerequisites](../v0110/README.md#reproduce-the-guest-checks)
with skifflet-v0140 as the installation, runtime and state directory name.
Use a fresh Debian 13 amd64 VM, no swap, no existing workloads for UIDs
70, 65530, 65531 or 65532, default-deny networking and no host shares.
Install the four binaries from this revision, prepare.py, images.json,
the restricted hosts file, [hub.json](hub.json), compose.yaml,
[import_image.py](import_image.py), [trial.py](trial.py) and guest.py
under /opt/skifflet-v0140. Keep these files root-owned and immutable to
workload users. Generate guest.py from the repository root.

```sh
sed 's/skifflet-v080/skifflet-v0140/g;s/MemoryMax=192M/MemoryMax=2G/g;s|else "IPAddressDeny=any",|else "IPAddressDeny=any", *([] if online else ["IPAddressAllow=127.0.0.1/32 10.42.0.0/24"]),|' \
  validation/v080/trial.py > guest.py
```

1. Check the platform digest independently. Apply the [temporary importer
   restrictions](../v080/README.md#reproduce-the-trial) to UID 65531 only.
   With no existing state directory, run
   `sudo python3 -IBu /opt/skifflet-v0140/import_image.py`.
   The online controller cannot run this Compose project.
2. Restore the firewall even if the import fails. Check the original
   firewall digest and absence of importer processes before continuing.
3. Provision the synthetic input on the guest from this directory, only
   at a previously unused location.

```sh
sudo install -d -o root -g root -m 0555 /srv/skifflet-v0140/input
sudo install -o root -g root -m 0444 billing.sql /srv/skifflet-v0140/input/billing.sql
sudo python3 -IBu /opt/skifflet-v0140/trial.py
```

The harness terminates the billing process twice. It verifies persistence,
moves the two synthetic datasets to a private evidence directory, then
removes the empty objects by exact ID and retires the local image.
The SQL source stays in place. The harness never changes firewall rules.
