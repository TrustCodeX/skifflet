# Install a dedicated delegated test node

This is a Linux amd64 laboratory preview. It is not the packaged alpha.
Use an empty VM for one placement with systemd, cgroup v2, D-Bus,
libseccomp, Python 3, GNU coreutils, util-linux and a private persistent
state directory on a separate verified block filesystem. Do not reuse a previous
controller's binary directory, ledger, identity or image store. No other
engine should own the paths below. Never run the agent as root.

## State volume before first start

On a replacement node, first complete the inventory, backup and retirement
checks below. A separate ext4 partition or logical volume is sufficient.
The guest does not need a whole second disk. Use a dedicated filesystem
distinct from the system root and the old controller state. Allow 4 GiB
for the two small fixture images as a starting estimate. An uncached
policy pull requires strictly more than 1664 MiB available on the state
filesystem, including after earlier pulls. Size for the actual inventory.

Configure a persistent mount before starting the engine. One layout mounts
the verified filesystem at /srv/skifflet-state and persistently bind mounts
a new empty root-owned 0700 subdirectory at /var/lib/skifflet-v0380.
This avoids putting filesystem housekeeping entries in the engine directory.
Never create that subdirectory before verifying the underlying mount.
Check the final mount and compare its UUID with the assigned filesystem
UUID independently. Use the filesystem UUID, not a partition identifier.

```sh
set -eu
state=/var/lib/skifflet-v0380
mountpoint -q "$state"
test "$(findmnt -n -o UUID -T "$state")" = "${DISK_UUID:?verified filesystem UUID}"
test "$(stat -c %d "$state")" != "$(stat -c %d /)"
test "$(stat -c %u:%g:%a "$state")" = 0:0:700
test "$(df -B1 --output=avail "$state" | tail -1)" -gt 1744830464
```

## Build and stage

Build on a compatible trusted builder from the reviewed revision. Include
the musl target for the static helpers and the development packages for
libseccomp. Transfer only verified artifacts to the node.

```sh
cargo build --locked --release -p skifflet-engine --features cloud-lab
cargo build --locked --release -p skifflet-cli
cargo build --locked --release -p skifflet-init --bins --target x86_64-unknown-linux-musl
```

On the fresh guest, as the operator with a verified copy of that layout,
check the agent package created the dedicated system account. Check the
guest UUID against the hypervisor and the filesystem UUID against the
expected private device. The directory must be empty, root-owned and
mode 0700. Ensure the persistent mount is configured for subsequent boots.
For a live system, persist or reprovision the OS files and account as well.

```sh
set -eu
id -u trustcode-cloud-agent
cat /sys/class/dmi/id/product_uuid
findmnt -T /var/lib/skifflet-v0380 -o TARGET,SOURCE,UUID,OPTIONS
base=/opt/skifflet-v0380
test ! -e "$base"
install -d -m 0755 "$base"
install -m 0555 target/release/skifflet target/release/skifflet-engine "$base/"
install -m 0555 target/x86_64-unknown-linux-musl/release/skifflet-init \
  target/x86_64-unknown-linux-musl/release/skifflet-net "$base/"
install -m 0444 crates/engine/images.json crates/engine/prepare.py "$base/"
```

## Provision the policy

Work from a root-controlled copy of validation/cloud-agent. Set the
repository, workload limit, loopback port range and resource ceilings in
delegation.json. Leave client_uid null in the template. The installation
procedure fills it with the numeric output of `id -u trustcode-cloud-agent`
on this guest. No login credentials belong in this file. Use the real
operator CA for the authorized test registry. The supplied unit restricts
registry traffic to loopback. Do not open egress to make an external
registry work.

Set VM_UUID and DISK_UUID to the two verified identifiers. For private
reads, install the [bearer drop-in and token](README.md#private-registry-option-adr-0095)
before the first engine start. Follow the [operator commands](README.md#build-and-install)
to render hub.json and the unit. For boot testing add a unit drop-in
at /etc/systemd/system/skifflet-v0380.service.d/boot.conf before starting.

```ini
[Unit]
RequiresMountsFor=/var/lib/skifflet-v0380
Before=trustcode-cloud-agent.service
```

Ensure the agent's own configuration uses engine_uid 0,
engine_socket /run/skifflet/delegated.sock and the same port range.
Do not configure an edge on a node without one. The application and
agent journals need their own persistence arrangements.

## Check startup

The template has no Install section. Link it explicitly to the boot target
on the test node. The engine creates /run/skifflet on each unit start.
Never fix a failed startup by chowning the operator socket.

```sh
set -eu
systemctl daemon-reload
systemctl add-wants multi-user.target skifflet-v0380.service
systemctl start skifflet-v0380.service
systemctl is-active skifflet-v0380.service
test "$(stat -c '%u:%g:%a' /run/skifflet)" = 0:0:755
test -S /run/skifflet/delegated.sock
test "$(stat -c '%u:%a' /run/skifflet/delegated.sock)" = "$(id -u trustcode-cloud-agent):600"
```

Wait for socket readiness before starting the unprivileged agent.
The systemd process start precedes socket readiness. After an approved
reboot, repeat the checks without manually creating the runtime directory.
Check the agent journal, catalog, health and site response separately.
A recreated socket does not prove automatic recovery of every project.
Boot qualification on a different node is a separate exercise.

## Replace the Paçoca 0.21 controller on a dedicated lab VM

Based on the OS package recipe at ce633d6. Confirm actual ownership and
dependencies locally first. This is an offline replacement with downtime.
It cannot migrate the previous ledger. If the node has managed applications,
first arrange a separate export and restore with their owner. Do not run
two controllers or let the OS provisioning profile reinstall the old package.

```sh
dpkg-query -W -f='${Package} ${Version}\n' tc-skifflet-08
dpkg -L tc-skifflet-08
systemctl list-dependencies --reverse skifflet-v0210.service
systemctl list-units --all 'tc-service@*' 'tc-http*' 'skifflet*'
apt-cache rdepends --installed tc-skifflet-08
apt-get -s remove tc-skifflet-08
findmnt -T /var/lib/skifflet-v0210
```

Record enabled and running units. Check for deployments in the OS service
manager, live traffic, timers, profile reconciliation and other running
engines. Abort if the removal simulation affects other packages, a managed
service is still present, a monitor will restart the old controller, or
there is no verified rollback. Retain the exact signed old package,
application data, secrets and configuration privately. Drain all workloads
through their original manager. Stop the Cloud agent if already running.
With a confirmed empty node, stop the old engine and take a consistent
offline backup or VM snapshot including its data disk. Verify that backup
before removal. Retain /var/lib/skifflet-v0210 separately.

```sh
systemctl disable --now skifflet-v0210.service
systemctl show -p ActiveState -p MainPID skifflet-v0210.service
# Continue only after the backup and checks above.
apt-get remove tc-skifflet-08
systemctl daemon-reload
systemctl mask skifflet-v0210.service
pgrep -a -x skifflet-engine || true
```

Confirm no engine remains. Do not purge, autoremove, run the old health
check against the new engine or repoint an old state mount. Install
the new files in the versioned directory. Use the CLI by absolute path.
After starting, verify exactly one skifflet-engine controller and its
systemd MainPID. Check the agent handshake and both test versions.
If a gate fails, drain the new scope if safe, stop the agent and new
controller, withdraw its boot link and stop the fixture. Preserve the
new scope separately. Restore the verified pre-removal snapshot offline
or unmask and reinstall the exact prior package, data and unit settings.
Verify the original health checks before resuming traffic. Never overlay
the two ledgers. A profile requiring the old package blocks this procedure.
