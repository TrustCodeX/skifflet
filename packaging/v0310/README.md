# Installed offline controller

This Linux amd64 preview installs the standalone engine under
`/opt/skifflet-v0310` and keeps its private state in
`/var/lib/skifflet-v0310`. It is separate from the alpha Debian package.
It requires a dedicated systemd guest with cgroup v2, Python 3, file,
nftables, no existing deployment at these paths and a reserved UID and
GID 65524. Use an offline guest with the reviewed firewall policy.
Check that neither ID is assigned to an unrelated user or group.

## First install

Build the locked workspace for Linux amd64. Install the **static** init
even when the other binaries target GNU. With both Rust targets installed
on a Linux amd64 builder, one way to prepare the inputs is

```sh
cargo build --locked --workspace --release
CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER=rust-lld \
  cargo build --locked --release --target x86_64-unknown-linux-musl \
  -p skifflet-init --bin skifflet-init
mkdir input
cp target/release/skifflet{,-engine,-net} input/
cp target/x86_64-unknown-linux-musl/release/skifflet-init input/
cp crates/engine/{images.json,prepare.py} input/
```

Use Bash for brace expansion. Transfer the reviewed binaries, this
directory and the two [verified offline images](../../validation/v0310/approved-images)
to root-owned staging directories. Check the digests and normalized
trees before installation. The image
directory contains only the two verified Skifflet image directories.
Never copy another installation's database, keys or runtime files.

Run the following as root in the guest, using the actual staging paths.

```sh
sh packaging/v0310/install.sh /path/to/input /path/to/images
systemctl is-enabled skifflet-v0310
systemctl status skifflet-v0310 skifflet-v0310-drain
/opt/skifflet-v0310/skifflet info --json
/opt/skifflet-v0310/skifflet ps --json
```

The installer refuses existing paths and units. If installation fails,
inspect the journal and the files it created before retrying. This is a
first installation workflow with no in-place upgrade or migration.

## Controls

The [controller](skifflet-v0310.service) uses systemd restart on failure
with a two-second delay and a limit of four starts per minute. The private
native API runs under the controller's mode 0700 runtime directory.
Only the reserved identity may use the separate Unix job endpoint.
Installation supplies no execution marker or Docker endpoint.

The operator must independently authorize exact images for each boot.
The [trial](../../validation/v0310/README.md) uses a one-time grant. A controller restart preserves the runtime directory on the
same boot. Removing the execution marker blocks admission and automatic
replacements. It does not stop running jobs. Stop them explicitly.

The [shutdown unit](skifflet-v0310-drain.service) stays active after
startup. Its stop hook asks the controller to save drain intent before
systemd stops the workload units. The hook waits only for that decision,
never for a unit ordered behind it. Inspect incomplete attempts before
authorizing recovery. An operator stop still wins.

## Decommission

First revoke grants, stop and retire all jobs, and confirm no active
attempts or volume owners. Preserve any required state and backups.
Disable and stop `skifflet-v0310.service`. The shutdown unit refuses
manual stops. With the controller disabled, it will go away at the next
normal shutdown. After that boot, verify both services are inactive and
compare the installed files with the originals before removing these
two unit files from `/etc/systemd/system` and running
`systemctl daemon-reload`. Remove the versioned binary directory only
after verifying ownership. Keep the state directory until explicit
retention and removal decisions have been made.
