#!/bin/bash
# Build one local-only CLI. Docker prepares Debian packages, never runs the VM.
set -euo pipefail
cd "$(dirname "$0")"
test "$(uname -sm)" = "Darwin arm64"
test "$(id -u)" != 0
mkdir -p target/native
df -h .
du -sh target ../stage1/target 2>/dev/null || true

export ZIG_BIN="${ZIG_BIN:-$(command -v zig || true)}"
if [[ -z "$ZIG_BIN" ]]; then
    ZIG_BIN=$(uv run --no-project --with ziglang==0.14.1 python -c \
        'import pathlib, ziglang; print(pathlib.Path(ziglang.__file__).parent / "zig")')
fi
test "$("$ZIG_BIN" version)" = 0.14.1

image=debian@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
builder=$(docker run --rm -d --platform linux/arm64 "$image" sleep 1800)
trap 'docker stop --timeout 3 "$builder" >/dev/null || true' EXIT
docker exec -i "$builder" bash -se <<'GUEST_BUILD'
test "$(dpkg --print-architecture)" = arm64
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -yqq --no-install-recommends systemd-sysv dbus python3 libseccomp2 cpio busybox-static
test "$(dpkg-query -W -f='${Version}' systemd)" = '257.13-1~deb13u1'
test "$(dpkg-query -W -f='${Version}' libseccomp2)" = 2.6.0-2
mkdir /inputs
cd /tmp
apt-get download linux-image-6.12.122+deb13-arm64=6.12.122-1
echo '38ed37c64600197d536b267dd11c650868f08c473b0a9b0c20b9ad90931c6911  linux-image-6.12.122+deb13-arm64_6.12.122-1_arm64.deb' | sha256sum -c -
dpkg-deb -x linux-image-*.deb kernel
GUEST_BUILD
docker cp -L "$builder:/usr/lib/aarch64-linux-gnu/libseccomp.so.2" target/native/libseccomp.so

# Zig 0.14.1 does not accept the Cortex-A53 erratum flag. This build runs
# only on Apple silicon. Forward all other arguments unchanged.
cat > target/cc <<'LINKER'
#!/bin/bash
options=()
for arg in "$@"; do
    if [[ "$arg" != "-Wl,--fix-cortex-a53-843419" ]]; then options+=("$arg"); fi
done
exec "$ZIG_BIN" cc -target aarch64-linux-gnu.2.36 "${options[@]}"
LINKER
chmod 0755 target/cc
export CARGO_INCREMENTAL=0 CARGO_PROFILE_DEV_DEBUG=line-tables-only
export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_GNU_LINKER="$PWD/target/cc"
export LIBSECCOMP_LIB_PATH="$PWD/target/native"
export CARGO_TARGET_DIR="$PWD/../stage1/target"
export ZIG_GLOBAL_CACHE_DIR="$CARGO_TARGET_DIR/zig-cache"
rustc --edition=2021 -C linker=rust-lld -C opt-level=s -C panic=abort -C strip=symbols \
    --target aarch64-unknown-linux-musl ../stage1/fixture.rs -o target/fixture
cargo build --manifest-path ../stage1/Cargo.toml --locked --release \
    --target aarch64-unknown-linux-gnu --features arm64-guest
cp "$CARGO_TARGET_DIR/aarch64-unknown-linux-gnu/release/skifflet-stage1" target/skifflet-stage1

for f in init session.service guest.py hub.py commands.py shell.py egress.py command-policy.json images.json \
         assemble.sh ../stage1/{run.py,audit.py,config.template.json} \
         target/{fixture,skifflet-stage1}; do
    docker cp "$f" "$builder:/inputs/"
done
docker exec "$builder" bash /inputs/assemble.sh
docker cp "$builder:/tmp/Image" target/
docker cp "$builder:/tmp/guest.cpio.gz" target/
echo 'e1d28f9ee80d90d3ced63d09ab184607db428608e716b85609dc52b5ae7edef0  target/Image' | shasum -a 256 -c -
printf 'let kernelSHA = "%s"\nlet ramdiskSHA = "%s"\n' \
    "$(shasum -a 256 target/Image | cut -d' ' -f1)" \
    "$(shasum -a 256 target/guest.cpio.gz | cut -d' ' -f1)" > target/Inputs.swift
printf 'let imageProfiles = #"""\n%s\n"""#\n' "$(cat images.json)" >> target/Inputs.swift
swiftc -O -warnings-as-errors -target arm64-apple-macosx14.0 \
    Skifflet.swift Hub.swift Terminal.swift Egress.swift target/Inputs.swift -o target/skifflet-mac
codesign --force --sign - --entitlements entitlements.plist target/skifflet-mac
codesign --verify --strict target/skifflet-mac
if [[ ! -L target/skifflet ]]; then ln -s skifflet-mac target/skifflet; fi
test "$(readlink target/skifflet)" = skifflet-mac
target/skifflet-mac self-test
target/skifflet-mac doctor
du -sh target "$CARGO_TARGET_DIR"
df -h .
