#!/usr/bin/env bash
# Run as root in a disposable systemd VM with operator-built binaries.
set -euo pipefail
umask 077
[[ $EUID == 0 && $# == 1 && $1 == /* ]]
d=$(realpath -e -- "$1")
for f in "$d" "$d"/{tests-skifflet-engine,tests-skifflet_client,skifflet}; do
    [[ -x $f && -O $f && ! -L $f ]]
    [[ -z $(find "$f" -maxdepth 0 -perm /022 -print) ]]
done
for base in /opt /run /var/lib; do
    [[ -d $base/skifflet-v0380 && ! -L $base/skifflet-v0380 ]]
done

sandbox() {
 systemd-run --quiet --collect --wait --pipe --unit="sf-catalog-test-$$-$1" \
  -p 'TemporaryFileSystem=/opt/skifflet-v0380:mode=0755,size=4M /run/skifflet-v0380:mode=0700,size=4M /var/lib/skifflet-v0380:mode=0700,size=4M' \
  -p PrivateNetwork=yes -p RestrictAddressFamilies=AF_UNIX -p ProtectSystem=strict -p PrivateTmp=yes -p PrivateDevices=yes -p NoNewPrivileges=yes -p CapabilityBoundingSet= \
  -p ProtectHome=yes -p MemoryMax=128M -p CPUQuota=50% -p TasksMax=16 -p LimitCORE=0 -p RuntimeMaxSec=20s -p UMask=0022 --setenv=SKIFFLET_OFFLINE=1 "${@:2}"
}

check() {
    local expected=$1 result
    shift
    result=$(sandbox "$@" --test-threads=1 </dev/null)
    grep -F "test result: ok. $expected passed;" <<<"$result"
}
check 1 client "$d/tests-skifflet_client" strict_schema
check 5 unit "$d/tests-skifflet-engine" '::catalog::tests::'
check 1 wire "$d/tests-skifflet-engine" '::catalog::tests::isolated_api' --ignored

# Optional single-service reference fixture, compact JSON on standard input.
if [[ ${CHECK_REFERENCE:-0} == 1 ]]; then
    raw=$(head -c 65537)
    view=$(printf '%s' "$raw" | sandbox shadow "$d/tests-skifflet-engine" \
        '::catalog::tests::shadow_status' --ignored --nocapture --test-threads=1)
    printf '%s\n%s\n' "$raw" "$view" | python3 -I -c '
import sys,json
if not __debug__: sys.exit(1)
s=json.loads(sys.stdin.readline())
v=json.loads(sys.stdin.read().split("shadow=")[1].splitlines()[0])
assert v["schema"]=="skifflet.catalog.compose/v1" and v["expires_ms"]-v["observed_ms"]==15000
a,=s["items"]
b,=v["items"]
for k in ("project","project_id","generation"):assert s[k]==b[k],k
for k in ("service","service_id","service_revision","invocation","live_instance","health","phase","bindings"):assert a[k]==b[k],k
assert b["live_instance"] and b["health"]=="healthy" and b["phase"]=="running"
assert b["interface_ready"] is None and a["image"].endswith("@"+b["image_digest"])
assert sorted(p["kind"] for p in b["bindings"])==["internal","loopback"]
print("PASS 1 live service, identity and digest match, healthy, 1 internal address, 1 loopback binding, readiness unknown, TTL 15s")
'
fi
