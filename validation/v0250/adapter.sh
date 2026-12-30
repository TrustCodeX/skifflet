#!/bin/sh
# Dedicated Linux lab profile. Only setpriv runs with setup capabilities.
set -eu
test "$(id -u)" = 0
test ! -e /run/docker.sock
uid=65524 socket=standalone grant=jobs/native unit=standalone hidden=control
test -S "/run/skifflet-v0250-$grant.sock"
test "$(stat -c '%u:%g:%a' /run/skifflet-v0250-$socket)" = ${uid}:${uid}:700
systemd-run --quiet --unit=skifflet-v0250-$unit --collect \
  -p Type=exec \
  -p UMask=0077 \
  -p NoNewPrivileges=yes \
  -p ReadWritePaths=/run/skifflet-v0250-$socket \
  -p PrivateDevices=yes \
  -p PrivateNetwork=yes \
  -p ProtectSystem=strict \
  -p ProtectHome=yes \
  -p "InaccessiblePaths=-/run/skifflet-v0250-$hidden -/run/skifflet-v0250-user -/var/log/journal -/run/log/journal -/run/systemd/private -/run/dbus /var/lib/skifflet-v0250 /run/skifflet-v0250 -/run/skifflet-v0250-client" \
  -p RestrictAddressFamilies=AF_UNIX \
  -p 'CapabilityBoundingSet=CAP_SETGID CAP_SETUID CAP_SETPCAP' \
  -p LimitCORE=0 \
  -p MemoryMax=32M \
  -p TasksMax=12 \
  /usr/bin/setpriv --reuid="$uid" --regid="$uid" --clear-groups --bounding-set=-all --no-new-privs /opt/skifflet-v0250/skifflet-docker --jobs
