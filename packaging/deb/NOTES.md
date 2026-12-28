# Skifflet v0.1.0-alpha.1

This developer preview packages the local Rust engine, CLI and read-only
service catalog for disposable amd64 VMs. The Debian package version is
`0.1.0~alpha.1`. Keep the package and its original VM together.

## Try it

Use Debian 13 with Linux 6.12 and systemd 257, or Ubuntu 26.04 with Linux
7.0 and systemd 259. Use 8 GiB of RAM, cgroup v2, persistent journald,
no swap, an unused UID and GID 65532 and at least 1 GiB free. Install the
downloaded file with APT. Installation leaves the service stopped.

```sh
sudo apt install ./skifflet_0.1.0~alpha.1_amd64.deb
skifflet --version
sudo skifflet doctor
sudo systemctl start skifflet
sudo skifflet impact drain B --scenario baseline
```

The impact scenario uses synthetic evidence. Follow
`/usr/share/doc/skifflet/README.md` for workload, recovery and removal
instructions. The engine retains private state after removal. Stop and
clean up all attempts before stopping the service and removing the package.

## Scope and known issues

Two checkout replicas, a job that exits 42 and a setup failure are the
only supported fixtures. Each is offline and limited to half a CPU,
64 MiB and 32 tasks. The catalog exports up to five attempts including
retained history. This preview excludes custom images, Compose, host
mounts, network traffic, live distributed impact and production use.

Earlier VM trials exposed late timers and a forced stop under load.
Use a dedicated guest and inspect any unexpected result. A fast-exit race
found during testing led to a change in this build. The launcher now
acknowledges the saved runtime state before the executor can proceed.

SHA-256 of the amd64 package is
`063d054f7916ecd058bf649e996786993df1ead07e636037421757f20d560666`.
