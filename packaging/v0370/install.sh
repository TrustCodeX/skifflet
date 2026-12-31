#!/bin/sh
# First install in a dedicated deny-egress guest. Never adopt an existing account context.
set -eu
umask 077
test "$(id -u)" = 0
test "$#" = 3 || { echo "Usage: sh install.sh BIN_DIR HOSTS_FILE LOGIN" >&2; exit 2; }
bin=$(realpath "$1")
hosts=$(realpath "$2")
uid=$(id -u -- "$3")
gid=$(id -g -- "$3")
home=$(getent passwd "$uid" | cut -d: -f6)
test "$uid" -ge 1000 && test "$uid" -lt 60000 || exit 1
test "$gid" -ge 1000 && test "$gid" -lt 60000 || exit 1
test -d "$home"
test "$(stat -c %u "$home")" = "$uid"
test "$(uname -m)" = x86_64
test -f /sys/fs/cgroup/cgroup.controllers
test -f "$hosts"
test "$(stat -c %u "$hosts")" = 0
if getent passwd 65531 || getent group 65531 || pgrep -u 65531; then
    echo "Importer identity already in use" >&2
    exit 1
fi
test "$(stat -c %u "$bin")" = 0
client=$(command -v docker)
test "$(stat -c %u "$(realpath "$client")")" = 0
if getent passwd 65517 || getent group 65517 || pgrep -u 65517; then
    echo "Adapter identity already in use" >&2
    exit 1
fi
cd "$(dirname "$0")"
base=/opt/skifflet-v0370
state=/var/lib/skifflet-v0370
policy=/etc/skifflet-v0370
unit=skifflet-v0370.service
adapter=skifflet-v0370-docker.service
unused() {
    if test -e "$1" || test -L "$1"; then
        echo "Refusing to replace $1" >&2
        exit 1
    fi
}
for path in "$base" "$state" "$policy" "$home/.docker-skifflet-v0370" /run/docker.sock \
    /run/skifflet-v0370 \
    /run/skifflet-v0370-jobs /run/skifflet-v0370-standalone; do
    unused "$path"
done
for name in "$unit" "$adapter"; do
    unused "/etc/systemd/system/$name"
    test "$(systemctl show "$name" -p LoadState --value)" = not-found
done
file "$bin/skifflet-init" | grep -Eq 'static-pie linked|statically linked'
echo "be24a4c6ba82b1db4f53bc34adc778bbeae12ab3b5bdaeab7d15846c0e5976bc  $client" | sha256sum -c -

mkdir -m0755 "$base"
mkdir -m0700 "$state" "$policy"
for name in skifflet skifflet-engine skifflet-init skifflet-net skifflet-docker; do
    install -m0555 "$bin/$name" "$base/"
done
printf '{}' > "$state/tags.json"
chmod 0400 "$state/tags.json"
install -m0400 automatic.json "$policy/"
install -m0444 "$hosts" "$base/hosts"
install -m0444 "$bin/prepare.py" "$bin/images.json" hub.json "$base/"

for name in "$unit" "$adapter"; do
    sed -e "s/@UID@/$uid/g" -e "s/@GID@/$gid/g" "$name.in" > "$base/$name"
done
systemd-analyze verify "$base/$unit" "$base/$adapter"
install -m0644 "$base/$unit" "$base/$adapter" /etc/systemd/system/
systemctl daemon-reload
systemctl start "$unit" "$adapter"
for count in $(seq 1 60); do
    if test -S /run/skifflet-v0370/api.sock && test -S /run/skifflet-v0370-standalone/api.sock; then
        break
    fi
    sleep 0.2
done
for name in "$unit" "$adapter"; do
    systemctl is-active "$name"
done
"$base/skifflet" policy show --json
test ! -e "$policy/execution.json"
test ! -e /run/skifflet-v0370/execution.json
cd /
as_client() {
    setpriv --reuid="$uid" --regid="$gid" --clear-groups --no-new-privs --bounding-set=-all \
        env -i PATH=/usr/local/bin:/usr/bin:/bin HOME="$home" "$@"
}
as_client mkdir -m0700 "$home/.docker-skifflet-v0370"
as_client "$client" --config "$home/.docker-skifflet-v0370" context create skifflet-v0370 --docker host=unix:///run/skifflet-v0370-standalone/api.sock
as_client "$client" --config "$home/.docker-skifflet-v0370" --context skifflet-v0370 version --format '{{.Client.Version}} {{.Server.Version}}'
