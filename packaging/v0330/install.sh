#!/bin/sh
# First install in a dedicated offline guest. Never adopt an existing account context.
set -eu
umask 077
test "$(id -u)" = 0
test "$#" = 3 || { echo "Usage: sh install.sh BIN_DIR VERIFIED_IMAGES_DIR LOGIN" >&2; exit 2; }
bin=$(realpath "$1")
images=$(realpath "$2")
uid=$(id -u -- "$3")
gid=$(id -g -- "$3")
home=$(getent passwd "$uid" | cut -d: -f6)
test "$uid" -ge 1000 && test "$uid" -lt 60000 || exit 1
test "$gid" -ge 1000 && test "$gid" -lt 60000 || exit 1
test -d "$home"
test "$(stat -c %u "$home")" = "$uid"
test "$(uname -m)" = x86_64
test -f /sys/fs/cgroup/cgroup.controllers
test "$(stat -c %u "$images")" = 0
test "$(stat -c %u "$bin")" = 0
test "$(stat -c %u /usr/local/bin)" = 0
if command -v docker || command -v skifflet || getent passwd 65521 || getent group 65521 || pgrep -u 65521; then
    echo "Command or adapter identity already in use" >&2
    exit 1
fi
cd "$(dirname "$0")"
base=/opt/skifflet-v0330
state=/var/lib/skifflet-v0330
policy=/etc/skifflet-v0330
unit=skifflet-v0330.service
adapter=skifflet-v0330-docker.service
barrier=skifflet-v0330-drain.service
unused() {
    if test -e "$1" || test -L "$1"; then
        echo "Refusing to replace $1" >&2
        exit 1
    fi
}
for path in "$base" "$state" "$policy" "$home/.docker" /run/docker.sock \
    /usr/local/bin/docker /usr/local/bin/skifflet /run/skifflet-v0330 \
    /run/skifflet-v0330-jobs /run/skifflet-v0330-standalone; do
    unused "$path"
done
for name in "$unit" "$barrier" "$adapter"; do
    unused "/etc/systemd/system/$name"
    test "$(systemctl show "$name" -p LoadState --value)" = not-found
done
file "$bin/skifflet-init" | grep -Eq 'static-pie linked|statically linked'
echo "be24a4c6ba82b1db4f53bc34adc778bbeae12ab3b5bdaeab7d15846c0e5976bc  $bin/docker" | sha256sum -c -

mkdir -m0755 "$base"
mkdir -m0700 "$state" "$policy"
for name in skifflet skifflet-engine skifflet-init skifflet-net skifflet-docker docker; do
    install -m0555 "$bin/$name" "$base/"
done
install -m0400 demo.json "$policy/"
install -m0444 "$bin/prepare.py" "$bin/images.json" hub.json drain.sh "$base/"
cp -a "$images" "$state/images"
for name in "$unit" "$barrier" "$adapter"; do
    sed -e "s/@UID@/$uid/g" -e "s/@GID@/$gid/g" "$name.in" > "$base/$name"
done
systemd-analyze verify "$base/$unit" "$base/$barrier" "$base/$adapter"
install -m0644 "$base/$unit" "$base/$barrier" "$base/$adapter" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now "$unit" "$adapter"
for count in $(seq 1 60); do
    if test -S /run/skifflet-v0330/api.sock && test -S /run/skifflet-v0330-standalone/api.sock; then
        break
    fi
    sleep 0.2
done
for name in "$unit" "$barrier" "$adapter"; do
    systemctl is-active "$name"
done
"$base/skifflet" policy show --json
test ! -e "$policy/execution.json"
ln -sT "$base/docker" /usr/local/bin/docker
ln -sT "$base/skifflet" /usr/local/bin/skifflet
cd /
as_client() {
    setpriv --reuid="$uid" --regid="$gid" --clear-groups --no-new-privs --bounding-set=-all \
        env -i PATH=/usr/local/bin:/usr/bin:/bin HOME="$home" "$@"
}
as_client mkdir -m0700 "$home/.docker"
as_client docker context create skifflet --docker host=unix:///run/skifflet-v0330-standalone/api.sock
as_client docker context use skifflet
as_client docker version --format '{{.Client.Version}} {{.Server.Version}}'
