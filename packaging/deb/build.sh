#!/bin/bash
# Run from the repository root on a clean Debian 13 amd64 build guest.
set -euo pipefail
test "$(dpkg --print-architecture)" = amd64
test "$(id -u)" != 0
umask 022
export LC_ALL=C.UTF-8
export SOURCE_DATE_EPOCH=1798416000 CARGO_INCREMENTAL=0
here=$PWD/packaging/deb
out=$here/target
mkdir -p "$out"
root=$(mktemp -d "$out/package.XXXXXXXX")
chmod 755 "$root"
lib=$root/usr/lib/skifflet
doc=$root/usr/share/doc/skifflet
install -d "$root/DEBIAN" "$root/usr/bin" "$root/usr/lib/systemd/system" "$lib" "$doc"
(
  cd experiments/stage9
  cargo test --locked --release --features alpha
  cargo build --locked --release --features alpha
  install -m 0555 target/release/skifflet "$lib/"
)
for item in 1:job 2:counter 4:limits; do
  rustc --edition=2021 -C linker=rust-lld -C opt-level=s -C panic=abort -C strip=symbols \
    --target x86_64-unknown-linux-musl "experiments/stage${item%:*}/fixture.rs" -o "$lib/${item#*:}"
  chmod 0555 "$lib/${item#*:}"
done
ln -s ../lib/skifflet/skifflet "$root/usr/bin/skifflet"
install -m 0644 experiments/stage6/catalog.py experiments/stage7/{reports,impact,replay,scenarios}.py \
  experiments/stage10/{reader,receiver}.py "$lib/"
install -m 0555 "$here/preflight" "$lib/"
(cd "$lib" && sha256sum *.py skifflet job counter limits preflight >manifest)
install -m 0644 "$here/skifflet.service" "$root/usr/lib/systemd/system/"
install -m 0644 "$here/README.md" "$doc/"
install -m 0644 LICENSE "$doc/copyright"
python3 -IB "$here/notices.py" | gzip -n -9 >"$doc/third-party.txt.gz"
gzip -n -9c "$(rustc --print sysroot)/share/doc/rust/COPYRIGHT-library.html" >"$doc/rust-library.html.gz"
install -m 0755 "$here/prerm" "$root/DEBIAN/"
for script in postinst postrm; do install -m 0755 "$here/reload" "$root/DEBIAN/$script"; done
cat >"$root/DEBIAN/control" <<'CONTROL'
Package: skifflet
Version: 0.1.0~alpha.1
Architecture: amd64
Section: admin
Priority: optional
Maintainer: Skifflet contributors <severino-tc@users.noreply.github.com>
Homepage: https://skifflet.com
Depends: libc6 (>= 2.41), libgcc-s1, libseccomp2, systemd (>= 257), dbus-bin, python3 (>= 3.11), coreutils, util-linux, procps
Description: Experimental local OCI engine and service catalog
 Developer alpha for disposable Debian 13 and Ubuntu 26.04 amd64 guests.
 Only fixed offline workloads are supported. Start the service manually.
CONTROL
(cd "$root" && find usr -type f -print0 | LC_ALL=C sort -z | xargs -0 md5sum >DEBIAN/md5sums)
deb=$out/skifflet_0.1.0~alpha.1_amd64.deb
dpkg-deb --root-owner-group --build "$root" "$deb"
dpkg-deb --info "$deb"
ldd "$lib/skifflet"
sha256sum "$deb"
