#!/bin/sh
# Dedicated Linux lab profile. Only setpriv runs with setup capabilities.
set -eu
test "$(id -u)" = 0
test ! -e /run/docker.sock
test -S /run/skifflet-v0230-reader/inventory.sock
test "$(stat -c '%u:%g:%a' /run/skifflet-v0230-docker)" = 65526:65526:700
systemd-run --quiet --unit=skifflet-v0230-docker --collect \
  -p Type=exec \
  -p UMask=0077 \
  -p NoNewPrivileges=yes \
  -p ReadWritePaths=/run/skifflet-v0230-docker \
  -p PrivateDevices=yes \
  -p PrivateNetwork=yes \
  -p ProtectSystem=strict \
  -p ProtectHome=yes \
  -p 'InaccessiblePaths=-/var/log/journal -/run/log/journal -/run/systemd/private -/run/dbus /var/lib/skifflet-v0230 /run/skifflet-v0230 -/run/skifflet-v0230-client' \
  -p RestrictAddressFamilies=AF_UNIX \
  -p 'CapabilityBoundingSet=CAP_SETGID CAP_SETUID CAP_SETPCAP' \
  -p LimitCORE=0 \
  -p MemoryMax=32M \
  -p TasksMax=12 \
  /usr/bin/setpriv --reuid=65526 --regid=65526 --clear-groups --bounding-set=-all --no-new-privs /opt/skifflet-v0230/skifflet-docker
