#!/bin/sh
set -eu
test "$(id -u)" = 70
test ! -e /run/secrets/pgpass
sleep 6
if ! test -s /data/pg/PG_VERSION; then
    initdb -D /data/pg --no-locale --auth-local=trust --auth-host=scram-sha-256 \
        --pwfile=/run/secrets/password
    # Avoid interface enumeration inside a restricted container.
    for cidr in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16; do
        echo "host postgres postgres $cidr scram-sha-256" >> /data/pg/pg_hba.conf
    done
fi
exec postgres -D /data/pg -h 0.0.0.0 -k /data -B 1024 -N 10 -c dynamic_shared_memory_type=mmap
