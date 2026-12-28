# Install the developer alpha from the beta suite

Use a disposable Debian 13 or Ubuntu 26.04 amd64 VM. Read the
[guest requirements and recovery steps](README.md) before installation.
These commands are for the published beta artifact only.

Keep any existing stable source. Add a separate source signed by the
store's public key. Check the expected fingerprint against the publisher
before trusting a different key. This example pins the reviewed key file
by SHA-256 and uses unique file names.

```sh
set -eu
key=$(mktemp)
curl -fsSL https://store.trustcode.me/apt/key.asc -o "$key"
echo "a5082a18227801063a97c8bc2d4a93e389d718e948e2f348ca348b2eb6b92f54  $key" | sha256sum -c -
sudo install -m 0644 "$key" /etc/apt/keyrings/skifflet-beta.asc
sudo tee /etc/apt/preferences.d/skifflet-beta >/dev/null <<'PINS'
Package: skifflet
Pin: release o=Capsula,n=beta
Pin-Priority: 100

Package: *
Pin: release o=Capsula,n=beta
Pin-Priority: -1
PINS
sudo tee /etc/apt/sources.list.d/skifflet-beta.sources >/dev/null <<'SOURCE'
Types: deb
URIs: https://store.trustcode.me/apt
Suites: beta
Components: main
Architectures: amd64
Signed-By: /etc/apt/keyrings/skifflet-beta.asc
SOURCE
sudo apt-get update -o Dir::Etc::sourcelist=sources.list.d/skifflet-beta.sources -o Dir::Etc::sourceparts=-
apt-cache policy skifflet
sudo apt-get install 'skifflet=0.1.0~alpha.1'
skifflet --version
sudo skifflet doctor
```

The package stays inactive until the operator starts it. After removing
the package, retire the dedicated source, preference and key above if
you no longer need the beta suite. Leave other APT sources and keys intact.
