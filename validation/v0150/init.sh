#!/bin/sh
set -eu
test "$(id -u)" = 70
test ! -e /run/secrets/pgpass
if ! test -s /data/pg/PG_VERSION; then
    initdb -D /data/pg --no-locale --auth-local=trust --auth-host=scram-sha-256 \
        --pwfile=/run/secrets/password
    echo 'host postgres postgres 10.42.0.3/32 scram-sha-256' >> /data/pg/pg_hba.conf
fi
exec postgres -D /data/pg -h 0.0.0.0 -k /tmp -B 1024 -N 10 -c dynamic_shared_memory_type=mmap
