#!/bin/sh
# One-shot lab bootstrap. No persistent grant after this boot.
set -eu
umask 077
cd /opt/skifflet-v0310
test "$(id -u)" = 0
case "${1:-boot}" in
    first) test ! -e armed-boot && test ! -e consumed-boot || exit 1 ;;
    boot)
        test "$(cat armed-boot)" != "$(cat /proc/sys/kernel/random/boot_id)"
        mv armed-boot consumed-boot ;;
    *) exit 1 ;;
esac
systemctl is-active skifflet-v0310 skifflet-v0310-drain
test ! -e /run/skifflet-v0310/execution-enabled
test ! -e /run/docker.sock
test "$(nft list ruleset | sha256sum)" = "$(cat firewall.sha256)"
sha256sum -c reviewed.sha256
install -d -o 65524 -g 65524 -m0700 /run/skifflet-v0310-user /run/skifflet-v0310-standalone
setpriv --reuid=65524 --regid=65524 --clear-groups --no-new-privs \
    env -i HOME=/run/skifflet-v0310-user PATH=/usr/bin:/bin DOCKER_CONFIG=/run/skifflet-v0310-user/config \
    ./docker context create skifflet-jobs --docker host=unix:///run/skifflet-v0310-standalone/api.sock
for n in $(seq 1 50); do
    if test -S /run/skifflet-v0310-jobs/native.sock; then break; fi
    sleep 0.2
done
test -S /run/skifflet-v0310/api.sock
sh adapter.sh
systemd-run --quiet --unit=skifflet-v0310-guard --on-active=10min \
    --timer-property=AccuracySec=1s --collect /usr/bin/python3 -IB /opt/skifflet-v0310/guard.py
systemctl is-active skifflet-v0310-guard.timer
./skifflet images --json | python3 -IB -c '
import json,sys
items=json.load(sys.stdin)["items"]
expected=dict(line.split() for line in open("approved-images"))
if len(items)!=2 or {i["tag"]:i["digest"] for i in items} != expected:
    raise SystemExit("image inventory mismatch")
'
install -m0400 approved-images /run/skifflet-v0310/approved
mv /run/skifflet-v0310/approved /run/skifflet-v0310/execution-enabled
