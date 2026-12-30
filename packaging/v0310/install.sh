#!/bin/sh
# First installation only. Inputs must be reviewed, local and root-owned.
set -eu
umask 077
test "$(id -u)" = 0
test "$#" = 2 || { echo "Usage: sh install.sh BIN_DIR VERIFIED_IMAGES_DIR" >&2; exit 2; }
bin=$(realpath "$1")
images=$(realpath "$2")
cd "$(dirname "$0")"
base=/opt/skifflet-v0310
state=/var/lib/skifflet-v0310
unit=skifflet-v0310.service
barrier=skifflet-v0310-drain.service
for path in "$base" "$state" /run/skifflet-v0310 /run/skifflet-v0310-jobs \
    "/etc/systemd/system/$unit" "/etc/systemd/system/$barrier"; do
    test ! -e "$path" && test ! -L "$path" || exit 1
done
for name in "$unit" "$barrier"; do
    test "$(systemctl show "$name" -p LoadState --value)" = not-found
done
test -f /sys/fs/cgroup/cgroup.controllers
test "$(uname -m)" = x86_64
test -d "$images"
test "$(stat -c '%u' "$images")" = 0
test "$(stat -c '%u' "$bin")" = 0
file "$bin/skifflet-init" | grep -Eq 'static-pie linked|statically linked'
mkdir -m0755 "$base"
mkdir -m0700 "$state"
for name in skifflet skifflet-engine skifflet-init skifflet-net; do
    install -m0555 "$bin/$name" "$base/"
done
install -m0444 "$bin/prepare.py" "$bin/images.json" hub.json drain.sh "$base/"
cp -a "$images" "$state/images"
systemd-analyze verify "./$unit" "./$barrier"
install -m0644 "$unit" "$barrier" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now "$unit"
for count in $(seq 1 50); do
    if test -S /run/skifflet-v0310/api.sock; then
        systemctl is-active "$unit"
        systemctl is-active "$barrier"
        test ! -e /run/skifflet-v0310/execution-enabled
        "$base/skifflet" info --json
        exit 0
    fi
    sleep 0.2
done
echo "Controller failed to become ready. Inspect the unit journal." >&2
exit 1
