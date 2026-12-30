#!/bin/sh
# One-shot lab bootstrap. No persistent grant after this boot.
set -eu
umask 077
cd /opt/skifflet-v0300
test "$(id -u)" = 0
test "$(cat armed-boot)" != "$(cat /proc/sys/kernel/random/boot_id)"
mv armed-boot consumed-boot
test ! -e /run/docker.sock
test "$(nft list ruleset | sha256sum)" = "$(cat firewall.sha256)"
sha256sum -c reviewed.sha256
install -d -o 65524 -g 65524 -m0700 /run/skifflet-v0300-user /run/skifflet-v0300-standalone
install -d -o 0 -g 65524 -m0750 /run/skifflet-v0300-jobs
setpriv --reuid=65524 --regid=65524 --clear-groups --no-new-privs \
    env -i HOME=/run/skifflet-v0300-user PATH=/usr/bin:/bin DOCKER_CONFIG=/run/skifflet-v0300-user/config \
    ./docker context create skifflet-jobs --docker host=unix:///run/skifflet-v0300-standalone/api.sock
systemd-run --quiet --unit=skifflet-v0300 --collect -p Type=exec \
    '--setenv=SKIFFLET_JOB_IMAGE=*' --setenv=SKIFFLET_OFFLINE=1 \
    -p RuntimeDirectory=skifflet-v0300 -p RuntimeDirectoryMode=0700 \
    -p StateDirectory=skifflet-v0300 -p StateDirectoryMode=0700 -p UMask=0077 \
    -p LimitCORE=0 -p MemoryMax=2G -p TasksMax=48 -p Restart=no \
    -p IPAddressDeny=any -p 'IPAddressAllow=127.0.0.1/32 10.42.0.0/23' \
    /opt/skifflet-v0300/skifflet-engine controller
for n in $(seq 1 50); do
    if test -S /run/skifflet-v0300-jobs/native.sock; then break; fi
    sleep 0.2
done
sh adapter.sh
systemd-run --quiet --unit=skifflet-v0300-guard --on-active=10min \
    --timer-property=AccuracySec=1s --collect /usr/bin/python3 -IB /opt/skifflet-v0300/guard.py
systemctl is-active skifflet-v0300-guard.timer
./skifflet images --json | python3 -IB -c '
import json,sys
items=json.load(sys.stdin)["items"]
expected=dict(line.split() for line in open("approved-images"))
if len(items)!=2 or {i["tag"]:i["digest"] for i in items} != expected:
    raise SystemExit("image inventory mismatch")
'
install -m0400 approved-images /run/skifflet-v0300/approved
mv /run/skifflet-v0300/approved /run/skifflet-v0300/execution-enabled
