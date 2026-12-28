#!/bin/sh
# Run on the trusted coordinator, outside the guest installation.
set -eu
umask 077
mkdir -m 700 "$1"
cd "$1"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
  -subj /CN=stage11-ephemeral -days 1 -keyout ca.key -out ca.pem \
  -addext 'basicConstraints=critical,CA:TRUE' -addext 'keyUsage=critical,keyCertSign'
for role in A B C D E collector driver; do
  dns="$role.stage11.test"
  openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
    -subj "/CN=$dns" -keyout "$role.key" -out "$role.csr"
  printf '%s\n' 'basicConstraints=critical,CA:FALSE' 'keyUsage=critical,digitalSignature' \
    'extendedKeyUsage=serverAuth,clientAuth' "subjectAltName=DNS:$dns" > leaf.ext
  openssl x509 -req -in "$role.csr" -CA ca.pem -CAkey ca.key -CAcreateserial \
    -days 1 -extfile leaf.ext -out "$role.pem"
  openssl verify -CAfile ca.pem -verify_hostname "$dns" "$role.pem"
done
