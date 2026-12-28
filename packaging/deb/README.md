# Skifflet 0.1.0-alpha.1

Use only on a dedicated disposable amd64 VM. Supported test profiles
are Debian 13 (Linux 6.12, systemd 257) and Ubuntu 26.04 (Linux 7.0,
systemd 259). Keep persistent journald storage, cgroup v2 with CPU,
memory and PIDs, swap disabled, UID and GID 65532 unused and at least
1 GiB free. The service requires a local filesystem with hard links.

Install the local package with APT. Nothing starts automatically.

```sh
sudo apt install ./skifflet_0.1.0~alpha.1_amd64.deb
skifflet --version
sudo skifflet doctor
sudo systemctl start skifflet
sudo skifflet run checkout-a --revision v1 --request demo-1
sudo skifflet ps
sudo skifflet services
sudo skifflet instances checkout
sudo skifflet impact drain B --scenario baseline
```

Copy the invocation from the receipt into the shell variable `id`.
Use a new request key per operation. Retry the same request with its
original key to retrieve the same receipt.

```sh
sudo skifflet inspect "$id"
sudo skifflet logs "$id"
sudo skifflet stop "$id" --request stop-1
sudo skifflet wait "$id"
sudo skifflet rm "$id" --request remove-1
sudo skifflet inspect "$id"
```

The two checkout slots are `checkout-a` and `checkout-b`. The short
`job-error` exits 42. The `setup-failure` test stops before OCI creation.
Only these four fixed workloads are available during normal use.
Each has an offline policy, half a CPU, 64 MiB and 32 tasks. The local
controller admits two active invocations. Catalog snapshots cover at most
five attempts including retained history. A larger history fails export.
Scenario impact uses synthetic evidence. No arbitrary images, Compose,
host mounts, live distributed traffic or production use are supported.

## Recovery and removal

The controller can stop while workloads remain under systemd. Start it
again and inspect each invocation. Wait for a terminal result and verify
cleanup before stopping the controller. A conflicting record requires
investigation. Never replace or delete a live ledger.

```sh
sudo systemctl stop skifflet
sudo apt remove skifflet
```

Wait for startup timers to finish before removal. State in
`/var/lib/skifflet-alpha1` remains private, including after purge.
To recover after removal, reinstall the same verified package and start
the service. A changed binary or fixture can invalidate the ledger.
Retain the stopped VM and original package for investigation. Start
another build on a clean guest. No state migration is provided.
