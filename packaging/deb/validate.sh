#!/bin/bash
# Root operator on a dedicated disposable VM, after checking the VM identity.
set -euo pipefail
umask 077
cd /opt/skifflet-alpha-review
base=/var/lib/skifflet-alpha1
deb=$PWD/skifflet_0.1.0~alpha.1_amd64.deb
drop=/run/systemd/system/skifflet.service.d
test "$(id -u)" = 0
systemd-detect-virt --vm --quiet

quiet_guest() {
    test -z "$(systemctl list-units --no-legend --state=activating,active,deactivating 'skifflet*.service' 's8d*.timer' 's8d*.service')"
    test ! -S /run/skifflet-alpha1/control
}

qualification() {
    install -d -m 0755 "$drop"
    test ! -e "$drop/qualification.conf"
    # Allow deliberate controller kills in quick succession.
    printf '[Unit]\nStartLimitIntervalSec=0\n[Service]\nEnvironment=SKIFFLET_QUALIFICATION=1\n' >"$drop/qualification.conf"
    systemctl daemon-reload
}

case "${1:-}" in
  startup)
    mode=${2:?smoke or series}
    [[ $mode = smoke || $mode = series ]]
    test "$(systemctl show skifflet -p Result --value)" = success
    test "$(systemctl show skifflet -p ActiveState --value)" = inactive
    quiet_guest
    batch=$(grep -E '^[a-f0-9]{32}$' "/root/alpha-$mode.log")
    rev=$(cat "/root/$mode-revision")
    opts=()
    if [[ $mode = smoke ]]; then opts+=(--smoke); fi
    cmp "/opt/skifflet-stage8/$rev/skifflet-stage8" /usr/lib/skifflet/skifflet
    python3 -IB review.py "$base" "$batch" "$rev" "${opts[@]}" >"/root/alpha-$mode.csv"
    tail -n +3 "/root/alpha-$mode.log" | tail -n "$(wc -l <"/root/alpha-$mode.csv")" | cmp - "/root/alpha-$mode.csv"
    test ! -e "/root/alpha-$mode"
    mv "$drop/review.conf" "/root/$mode.conf"
    systemctl daemon-reload
    mv "$base" "/root/alpha-$mode"
    ;;
  before)
    quiet_guest
    test ! -e "$base"
    install -d -m 0700 "$base"
    qualification
    python3 -IB test9.py before
    ;;
  after)
    # Reboot cleared the transient setting. Use the same fault profile to
    # distinguish a busy checkout-c from an unsupported normal workload.
    qualification
    python3 -IB test9.py after
    python3 -IB audit9.py "$base" >/root/engine.csv
    quiet_guest
    test ! -e /root/alpha-engine
    mv "$drop/qualification.conf" /root/alpha-engine.conf
    systemctl daemon-reload
    mv "$base" /root/alpha-engine
    ;;
  catalog)
    quiet_guest
    test ! -e "$base"
    python3 -IB test10.py
    digest=$(sha256sum impact.csv | cut -d' ' -f1)
    python3 -IB audit10.py "$base-trial" "$digest" >/root/catalog.csv
    cmp "$base-trial/impact.csv" impact.csv
    quiet_guest
    ;;
  package)
    quiet_guest
    python3 -IB measure.py >/root/memory.csv
    quiet_guest
    id=$(cat "$base/review-job")
    original=$(sha256sum "$base/ledger.db")
    apt-get -y remove skifflet >remove.log
    test ! -e /usr/bin/skifflet
    test "$original" = "$(sha256sum "$base/ledger.db")"
    apt-get -y install "$deb" >reinstall.log
    quiet_guest
    test -z "$(dpkg --verify skifflet)"
    skifflet doctor
    systemctl start skifflet
    sleep 1
    skifflet wait "$id" --json | python3 -Ic 'import sys,json; r=json.load(sys.stdin); sys.exit(0 if r["clean"] and r["result"]["code"]==42 else 1)'
    systemctl stop skifflet
    quiet_guest
    cat /root/memory.csv
    ;;
  *) exit 2 ;;
esac
