#!/bin/sh
# First installation only. Inputs must be reviewed, local and root-owned.
set -eu
umask 077
test "$(id -u)" = 0
test "$#" = 2 || { echo "Usage: sh install.sh BIN_DIR VERIFIED_IMAGES_DIR" >&2; exit 2; }
bin=$(realpath "$1")
images=$(realpath "$2")
cd "$(dirname "$0")"
base=/opt/skifflet-v0320
state=/var/lib/skifflet-v0320
unit=skifflet-v0320.service
barrier=skifflet-v0320-drain.service
adapter=skifflet-v0320-docker.service
policy=/etc/skifflet-v0320
client=/etc/skifflet-v0320-client
for uid in 65522 65523; do
    if getent passwd "$uid" || getent group "$uid" || pgrep -u "$uid"; then
        echo "Reserved identity already in use" >&2
        exit 1
    fi
done
test ! -e /run/docker.sock
for path in "$base" "$state" "$policy" "$client" /run/skifflet-v0320-standalone /run/skifflet-v0320 /run/skifflet-v0320-jobs \
    "/etc/systemd/system/$adapter" "/etc/systemd/system/$unit" "/etc/systemd/system/$barrier"; do
    test ! -e "$path" && test ! -L "$path" || exit 1
done
for name in "$unit" "$barrier" "$adapter"; do
    test "$(systemctl show "$name" -p LoadState --value)" = not-found
done
test -f /sys/fs/cgroup/cgroup.controllers
test "$(uname -m)" = x86_64
test -d "$images"
test "$(stat -c '%u' "$images")" = 0
test "$(stat -c '%u' "$bin")" = 0
file "$bin/skifflet-init" | grep -Eq 'static-pie linked|statically linked'
echo "be24a4c6ba82b1db4f53bc34adc778bbeae12ab3b5bdaeab7d15846c0e5976bc  $bin/docker" | sha256sum -c -
mkdir -m0755 "$base"
mkdir -m0700 "$policy"
mkdir -m0700 "$state"
for name in skifflet skifflet-engine skifflet-init skifflet-net skifflet-docker docker; do
    install -m0555 "$bin/$name" "$base/"
done
install -m0555 client "$base/"
install -m0400 demo.json "$policy/"
install -d -m0700 -o 65522 -g 65522 "$client"
setpriv --reuid=65522 --regid=65522 --clear-groups --no-new-privs --bounding-set=-all \
    env -i PATH=/usr/bin:/bin HOME=/nonexistent DOCKER_CONFIG="$client" \
    "$base/docker" context create skifflet \
    --docker host=unix:///run/skifflet-v0320-standalone/api.sock
chown -R 0:65522 "$client"
find "$client" -type d -exec chmod 0750 {} +
find "$client" -type f -exec chmod 0640 {} +
install -m0444 "$bin/prepare.py" "$bin/images.json" hub.json drain.sh "$base/"
cp -a "$images" "$state/images"
systemd-analyze verify "./$unit" "./$barrier" "./$adapter"
install -m0644 "$unit" "$barrier" "$adapter" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now "$unit" "$adapter"
for count in $(seq 1 50); do
    if test -S /run/skifflet-v0320/api.sock && test -S /run/skifflet-v0320-standalone/api.sock; then
        systemctl is-active "$unit"
        systemctl is-active "$barrier"
        systemctl is-active "$adapter"
        test ! -e "$policy/execution.json"
        "$base/client" version --format '{{.Client.Version}} {{.Server.Version}}'
        "$base/skifflet" info --json
        exit 0
    fi
    sleep 0.2
done
echo "Controller failed to become ready. Inspect the unit journal." >&2
exit 1
