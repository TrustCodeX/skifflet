#!/bin/bash
# Run only from a trusted root-owned installation on the independent edge.
set -euo pipefail
umask 077
cd /opt/skifflet-gateway
old=pulse-ha.service
new=skifflet-gateway.service
guard=skifflet-gateway-recover
ref=/etc/skifflet-gateway/baseline.json
test "$EUID" = 0
test "$(hostname -s)" = "$(cat /etc/skifflet-gateway/edge)"
sha256sum --quiet -c /etc/skifflet-gateway/reference.sha256

owns_listener() {
    local pid sockets
    pid=$(systemctl show "$1" -p MainPID --value)
    sockets=$(ss -Hlnpt 'sport = :18081')
    [[ $pid -gt 1 && $sockets != *$'\n'* && $sockets == *"127.0.0.1:18081 "* && $sockets == *"pid=$pid,"* ]]
}

check_candidate() {
    owns_listener "$new"
    local pid
    pid=$(systemctl show "$new" -p MainPID --value)
    test "$(awk '/^Uid:/{print $2}' /proc/"$pid"/status)" -gt 0
    test "$(readlink /proc/"$pid"/exe)" = "$PWD/skifflet-gateway"
    test "$(systemctl show "$new" -p NRestarts --value)" = 0
    test "$(systemctl show "$new" -p MemoryMax --value)" = 134217728
    test "$(systemctl show "$new" -p CPUQuotaPerSecUSec --value)" = 500ms
}

restore() {
    trap - EXIT
    echo "restoring reference"
    systemctl disable --now "$new"
    systemctl enable --now "$old"
    timeout 45s python3 -I qualify.py check <"$ref"
    owns_listener "$old"
    test "$(systemctl is-enabled "$old")" = enabled
    test "$(systemctl is-enabled "$new")" = disabled
    echo "reference recovered"
}

case "${1:-}" in
    restore) restore; exit 0 ;;
    switch) ;;
    *) exit 2 ;;
esac

sha256sum --quiet -c /etc/skifflet-gateway/candidate.sha256
test ! -e "$ref"
test "$(systemctl is-enabled "$old")" = enabled
test "$(systemctl is-enabled "$new")" = disabled
test "$(systemctl show "$new" -p ActiveState --value)" = inactive
test "$(systemctl show "$guard.timer" -p LoadState --value)" = not-found
owns_listener "$old"
timeout 20s python3 -I qualify.py capture >"$ref"
systemd-run --quiet --collect --unit="$guard" --on-active=120s --timer-property=AccuracySec=1s \
    /bin/bash "$PWD/handoff.sh" restore
trap 'rc=$?; restore; systemctl stop "$guard.timer"; exit "$rc"' EXIT
echo "handoff_ns $(date +%s%N)"
systemctl stop "$old"
systemctl start "$new"
timeout 45s python3 -I qualify.py check <"$ref"
check_candidate
systemctl enable --no-reload "$new"
systemctl disable --no-reload "$old"
systemctl daemon-reload
test "$(systemctl is-enabled "$new")" = enabled
test "$(systemctl is-enabled "$old")" = disabled
test "$(systemctl show "$old" -p ActiveState --value)" = inactive
check_candidate
systemctl stop "$guard.timer"
trap - EXIT
echo "committed_ns $(date +%s%N)"
