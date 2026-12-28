# TrustCode OS 0.1 Paçoca Live · amd64 beta installation

## Scope

This check covers installation from the [public beta](https://store.trustcode.me/apps/skifflet?channel=beta)
and a short local workload test. The release is `0.1.0-alpha.1`.
APT uses `0.1.0~alpha.1`. The package and executable SHA-256 digests
match the [original Debian and Ubuntu qualification](RESULTS.md).

We used a disposable VirtualBox VM with four vCPUs, 8 GiB RAM, NAT
without forwarded ports, a serial console and no persistent disk. The
guest reported Debian 13, variant `pacoca`, Linux 6.12.117, systemd 257.13,
an overlay root, journald storage and no swap. All nine dependencies
were present before the download.

The test media preserved the original Live root filesystem. Before
transfer, we removed the enrollment credential from a private copy,
replaced the media agent with a local test script and masked the
enrollment service at boot. The script started DHCP and D-Bus and
used the existing APT public key. No host was enrolled. The default
Live console does not provide an anonymous administrative shell.

## Procedure for a disposable test guest

Run as root in an authorized test session. Check the UTC clock first.
If the package manager reports a signature from the future, fix the
clock and retry with signature verification enabled. Keep the existing
stable source unchanged. Use this procedure only with the reviewed
key and an empty beta configuration.

```sh
set -eu
echo 'a5082a18227801063a97c8bc2d4a93e389d718e948e2f348ca348b2eb6b92f54  /etc/apt/keyrings/capsula.asc' | sha256sum -c -
test ! -e /etc/apt/preferences.d/skifflet-beta
test ! -e /etc/apt/sources.list.d/skifflet-beta.sources
cat >/etc/apt/preferences.d/skifflet-beta <<'PINS'
Package: skifflet
Pin: release o=Capsula,n=beta
Pin-Priority: 100

Package: *
Pin: release o=Capsula,n=beta
Pin-Priority: -1
PINS
sed 's/^Suites: stable$/Suites: beta/; /^Components:/a Architectures: amd64' \
  /etc/apt/sources.list.d/capsula.sources >/etc/apt/sources.list.d/skifflet-beta.sources

beta_apt_get() {
  apt-get -o Dir::Etc::sourcelist=sources.list.d/skifflet-beta.sources \
    -o Dir::Etc::sourceparts=- "$@"
}

beta_apt_get update --error-on=any
apt-cache policy skifflet
beta_apt_get -y --no-install-recommends --download-only install 'skifflet=0.1.0~alpha.1'
echo '063d054f7916ecd058bf649e996786993df1ead07e636037421757f20d560666  /var/cache/apt/archives/skifflet_0.1.0~alpha.1_amd64.deb' | sha256sum -c -
beta_apt_get -y --no-download --no-install-recommends install 'skifflet=0.1.0~alpha.1'
dpkg --verify skifflet
skifflet --version
skifflet doctor
```

Use the [operator guide](README.md) for manual startup, workload
commands and cleanup. Keep all workload networking disabled.

## Observations

An initial harness check used the unit's enablement flags to detect
the boot mask. We corrected the check to require the actual loaded
state to be masked and the service inactive. A subsequent stable index
request failed signature verification because the signature time was
ahead of the VM clock. The repository signs each response at request
time. For this test only we measured the guest clock against four
TLS-verified HTTPS Date responses from the store and adjusted the
guest clock before requesting the indexes. We kept the key, TLS
checks and APT verification policy unchanged.

| Observation | First complete boot | Second complete boot |
| --- | --- | --- |
| Estimated clock lag before adjustment | 2.471 s | 2.326 s |
| Previous executable, ledger, cached package or beta settings | Absent | Absent |
| Stable index and original source | Package absent, source unchanged | Package absent, source unchanged |
| Signed beta download and archive digest | Match | Match |
| Installed executable, package verification and doctor | Pass | Pass |
| Service immediately after install | Inactive | Inactive |
| Checkout running and visible in catalog | Yes | Yes |
| Synthetic drain of B from A, D, E | Reduced redundancy, blocked, unknown | Reduced redundancy, blocked, unknown |
| Checkout exit and short job exit | 0 and 42 | 0 and 42 |
| Active units and control socket after cleanup | None | None |

The two runs used the same read-only media and distinct boot IDs. The
first session ended with the package installed and the local ledger
present. The second required a fresh download and installation. The
Live overlay loses both the installation and the ledger across boots.
Both shutdowns reported busy Live mounts during teardown after the
workloads and controller had stopped. Both reached power-off.

This result covers the public beta path only. The stock enrollment
workflow and stable package profiles were outside the test. A stable
profile alone will not install this beta. There is no persistence,
Cloud ARM64, physical host or production qualification here.
