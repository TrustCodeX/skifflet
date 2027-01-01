# Two-image HTTPS registry fixture

Only for a disposable amd64 guest with the delegated controller. The
bundle supplies refs, blobs, serve.py and skifflet-fixture.service. The
two synthetic sites answer /health with exactly the two bytes `ok`
and / with `a-static` or `b-static` on port 8080. Require the health
body SHA-256 of `printf %s ok`. Deploy the digest references from refs in
order, then reuse the first one. Use one replica, 250 millicores, 64 MiB
and no environment variables.

Verify SHA256SUMS first. As root in this directory, check 127.0.0.1:443 is
free, no conflicting vhost or wildcard listener exists and registry.example
resolves exclusively to 127.0.0.1 on this guest. Add that mapping to the
guest's own /etc/hosts if absent. Never change public DNS. The service
does not bind to an external interface. It implements only GET requests
for the six fixed content objects under /v2/acme/site, with bearer auth.
It does not issue tokens, support tags or implement push.

```sh
set -eu
test ! -e /opt/skifflet-fixture
install -d -m 0755 /opt/skifflet-fixture/blobs
install -m 0444 serve.py refs /opt/skifflet-fixture/
install -m 0444 blobs/* /opt/skifflet-fixture/blobs/
install -m 0644 skifflet-fixture.service /etc/systemd/system/
systemctl daemon-reload
```

Run this block once per fresh boot **before** the first remote pull.
Generate the key and token locally. Nothing in the artifact grants access
to a live registry. Do not print these files or use real credentials.

```sh
set -eu
umask 077
d=/run/skifflet-fixture
test ! -e "$d"
install -d -m 0700 "$d" /run/skifflet-registry
openssl req -x509 -newkey rsa:2048 -nodes -days 1 \
  -subj /CN=registry.example -addext subjectAltName=DNS:registry.example \
  -keyout "$d/key" -out "$d/certificate"
openssl rand -hex 32 > "$d/token"
chmod 0400 "$d/key" "$d/token"
key=$(printf '%s' registry.example/acme/site | sha256sum | cut -d' ' -f1)
install -m 0400 "$d/token" "/run/skifflet-registry/$key"
install -m 0444 "$d/certificate" /opt/skifflet-v0380/registry.pem
systemctl start skifflet-fixture.service
systemctl is-active skifflet-fixture.service
```

Use the public certificate above for the registry.pem install step.
Enable the bearer drop-in before initializing the ledger. Do not run
the second token provisioning example if this block installed the token.
Check readiness before deploying. An anonymous GET to a manifest must
return 401. The certificate lasts one day. The registry is deliberately
transient. Keep it stopped during an offline recovery test. After a boot,
cached images do not require the registry. Fresh pulls need this setup
again. Stop skifflet-fixture.service and remove the test-only mapping
when retiring the fixture.
