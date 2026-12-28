#!/bin/sh
# Installed root-owned, invoked via the isolated management channel.
set -eu
set -- "$1" "$2"
case "$1:$2" in
  serve:[A-E]) who=$2 ;;
  collect:direct|collect:stale|collect:gateway|collect:inventory) who=collector ;;
  measure:direct|measure:gateway) who=driver ;;
  *) exit 2 ;;
esac
role=$1 arg=$2
if [ "$role" = serve ]; then
  set -- --unit=skifflet-s11-fixture
else
  set -- --wait --pipe
fi
exec systemd-run --quiet --collect --service-type=exec "$@" \
  -p NetworkNamespacePath=/run/netns/stage11 -p DynamicUser=yes \
  -p NoNewPrivileges=yes -p CapabilityBoundingSet= -p RestrictAddressFamilies=AF_INET \
  -p ProtectSystem=strict -p PrivateDevices=yes -p ProtectHome=yes \
  -p PrivateTmp=yes -p ProtectProc=invisible -p TasksMax=8 -p MemoryMax=64M \
  -p CPUQuota=50% -p LimitCORE=0 -p RuntimeMaxSec=1800 \
  -p LoadCredential=ca:/run/s11-keys/ca.pem \
  -p LoadCredential=leaf:/run/s11-keys/"$who".pem \
  -p LoadCredential=key:/run/s11-keys/"$who".key \
  /usr/bin/python3 -IB /opt/skifflet-stage11/fixture.py "$role" "$arg"
