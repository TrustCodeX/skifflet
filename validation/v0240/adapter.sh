#!/bin/sh
# Dedicated Linux lab profile. Only setpriv runs with setup capabilities.
set -eu
test "$(id -u)" = 0
test ! -e /run/docker.sock
case "${1:-}" in
  reader) uid=65526 socket=docker grant=reader/inventory unit=docker hidden=control; set -- ;;
  control) uid=65525 socket=writer grant=control/lifecycle unit=writer hidden=reader; set -- --control ;;
  *) exit 2 ;;
esac
test -S "/run/skifflet-v0240-$grant.sock"
test "$(stat -c '%u:%g:%a' /run/skifflet-v0240-$socket)" = ${uid}:${uid}:700
systemd-run --quiet --unit=skifflet-v0240-$unit --collect \
  -p Type=exec \
  -p UMask=0077 \
  -p NoNewPrivileges=yes \
  -p ReadWritePaths=/run/skifflet-v0240-$socket \
  -p PrivateDevices=yes \
  -p PrivateNetwork=yes \
  -p ProtectSystem=strict \
  -p ProtectHome=yes \
  -p "InaccessiblePaths=-/run/skifflet-v0240-$hidden -/run/skifflet-v0240-admin -/var/log/journal -/run/log/journal -/run/systemd/private -/run/dbus /var/lib/skifflet-v0240 /run/skifflet-v0240 -/run/skifflet-v0240-client" \
  -p RestrictAddressFamilies=AF_UNIX \
  -p 'CapabilityBoundingSet=CAP_SETGID CAP_SETUID CAP_SETPCAP' \
  -p LimitCORE=0 \
  -p MemoryMax=32M \
  -p TasksMax=12 \
  /usr/bin/setpriv --reuid="$uid" --regid="$uid" --clear-groups --bounding-set=-all --no-new-privs /opt/skifflet-v0240/skifflet-docker "$@"
