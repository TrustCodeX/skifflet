#!/bin/bash
# Inside an ephemeral Debian ARM64 build container, with no host mounts.
set -euo pipefail
test "$(dpkg --print-architecture)" = arm64
test -d /tmp/kernel/boot
cd /tmp
mkdir -p archive/{bin,dev,proc,newroot,image}
cd archive
cp /bin/busybox bin/
install -m 0755 /inputs/init init
python3 - <<'PY'
import lzma, pathlib
p = pathlib.Path
for name in ("virtio-rng.ko", "autofs4.ko", "vsock.ko", "vmw_vsock_virtio_transport_common.ko",
             "vmw_vsock_virtio_transport.ko"):
    p(name).write_bytes(lzma.decompress(next(p("/tmp/kernel").rglob(name + ".xz")).read_bytes()))
PY

# Positive list only. No builder home directories, network state or machine IDs.
cd image
mkdir -p dev proc sys run root tmp etc var/{lib,log,tmp} usr/{bin,sbin,lib,share} opt/skifflet-stage1
chmod 1777 tmp var/tmp
chmod 0700 root
ln -s usr/bin bin
ln -s usr/lib lib
ln -s usr/sbin sbin
cp -a /usr/lib/{aarch64-linux-gnu,ld-linux-aarch64.so.1,python3.*,systemd,os-release,tmpfiles.d,sysusers.d} usr/lib/
cp -a /usr/share/dbus-1 usr/share/
cp -a /usr/bin/{dbus-daemon,systemctl,systemd-run,journalctl,python3,python3.*,stat,sh,dash,mount,umount} usr/bin/
cp -a /usr/bin/{systemd-sysusers,systemd-tmpfiles,systemd-firstboot} usr/bin/
ln -s ../lib/systemd/systemd usr/sbin/init
cp /usr/sbin/ldconfig usr/sbin/
cp -a /etc/ld.so.conf /etc/ld.so.conf.d etc/
cp -a /etc/{os-release,debian_version,nsswitch.conf,passwd,group,dbus-1} etc/
touch etc/machine-id
echo skifflet > etc/hostname
mkdir -p etc/systemd/system
install -m 0644 /inputs/session.service etc/systemd/system/session.service
sed 's/TimeoutStartSec=45s/TimeoutStartSec=645s/' /inputs/session.service > etc/systemd/system/shell.service
find usr -type d -name __pycache__ -prune -exec rm -r {} +
cd opt/skifflet-stage1
install -m 0555 /inputs/{skifflet-stage1,fixture,run.py,audit.py,guest.py,hub.py,commands.py,shell.py,egress.py} .
install -m 0444 /inputs/{command-policy.json,images.json} .
sed 's/SCMP_ARCH_X86_64/SCMP_ARCH_AARCH64/' /inputs/config.template.json > config.template.json
chmod 0444 config.template.json
python3 - <<'PY'
import hashlib, json, pathlib
p = pathlib.Path
files = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in p(".").iterdir()}
p("inputs.json").write_text(json.dumps(files, sort_keys=True))
PY
chmod 0444 inputs.json
cd /tmp/archive
find . -print0 | LC_ALL=C sort -z | cpio --null --quiet -o -H newc | gzip -1n > /tmp/guest.cpio.gz
cp /tmp/kernel/boot/vmlinuz-* /tmp/Image
sha256sum /tmp/Image /tmp/guest.cpio.gz
