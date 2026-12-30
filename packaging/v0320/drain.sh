#!/bin/sh
# Workload stop jobs wait for this unit. Only wait for the ledger commit.
set -eu
cd /run/skifflet-v0320 || exit 0
test -S api.sock || exit 0
touch drain
for count in $(seq 1 80); do
    if test -f drain.ack; then
        echo "Service drain acknowledged"
        exit 0
    fi
    sleep 0.1
done
echo "No drain acknowledgement. Inspect prior attempts before recovery." >&2
exit 1
