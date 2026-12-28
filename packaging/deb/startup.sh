#!/bin/bash
# Disposable qualification VM only. Keep the original cgroup and intent checks.
set -euo pipefail
cd /opt/skifflet-alpha-review
mode=${1:?smoke or series}
[[ "$mode" = smoke || "$mode" = series ]]
jobs=${2:-8}
[[ $jobs =~ ^[1-8]$ ]]
base=/var/lib/skifflet-alpha1
test ! -e "$base/ledger.db"
test ! -e "/root/alpha-$mode"
test "$(systemctl show skifflet -p ActiveState --value)" = inactive
install -m 0555 /usr/lib/skifflet/skifflet skifflet-stage8
cmp skifflet-stage8 /usr/lib/skifflet/skifflet
rev=$(sha256sum audit.py config.template.json fixture skifflet-stage8 stage1.py trial.py | sha256sum | cut -d' ' -f1)
dest=/opt/skifflet-stage8/$rev
install -d "$dest"
install -m 0555 audit.py config.template.json fixture skifflet-stage8 stage1.py trial.py "$dest/"
drop=/run/systemd/system/skifflet.service.d
install -d "$drop"
test ! -e "$drop/review.conf"
cat >"$drop/review.conf" <<EOF
[Service]
ExecStart=
ExecStart=/usr/bin/python3 -IB $dest/trial.py $mode --jobs $jobs
MemoryMax=512M
TasksMax=128
StandardOutput=file:/root/alpha-$mode.log
EOF
systemctl daemon-reload
systemctl start skifflet
echo "$rev" >"/root/$mode-revision"
