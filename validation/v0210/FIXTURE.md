# Portable invoice shop

Use [shop.yaml](shop.yaml) only on dedicated, offline Linux amd64 guests.
The Nginx frontend reaches the Rust API on `front`. The API reaches
PostgreSQL and Redis on `back`. Both networks are internal. Redis accepts
unauthenticated requests on this disposable segment. Never expose it.
The API has a synthetic database administrator account. This fixture is
unsuitable for real users, untrusted peers or production data.

## Build the same images for both guests

Start with the [v0.20 verified local blobs](../v0200/README.md#reproduce-in-disposable-installations),
including the source layers and the three manifests in its shop.yaml.
Use a new staging directory and a trusted checkout. The API is
[unchanged](../v0200/api.rs). The updated PostgreSQL script delays
startup six seconds, uses SCRAM for private IPv4 clients and keeps its
Unix socket under /data. No fixed container address is required.
Nginx reads its resolver at startup. Both HTTP health checks run inside
their images. The extra `/probe edge` DNS diagnostic can exceed the
health timeout on an internal network and is excluded from readiness.

```sh
rustc --edition 2021 -D warnings --target x86_64-unknown-linux-musl \
  -C linker=rust-lld -C opt-level=s -C strip=symbols -C panic=abort \
  validation/v0210/probe.rs -o "$stage/probe"
python3 -IB validation/v0210/fixtures.py "$v0200_blobs" "$stage" > "$stage/refs"
cp validation/v0210/shop.yaml validation/v0210/policy.py "$stage/"
cd "$stage"
sed 's/original/updated/' shop.yaml > next.yaml
while read -r ref; do grep -F "$ref" shop.yaml || exit 1; done < refs
mkdir -p layout/blobs
cp index.json oci-layout layout/
cp -R blobs layout/blobs/sha256
tar -C layout -cf ../shop.tar blobs index.json oci-layout
```

The builder checks parent digests and sizes. It appends one layer to
billing and nginx, leaves Redis intact and writes a flat blob store and
OCI index. The /data directory supplies the empty volume's initial
ownership for UID 70. Both billing services share the same digest.
The image declares a separate, unused /var/lib/postgresql/data volume.
Check the exact output against the project pins. Rebuilding the same
sources with different tools may require a new review. Recorded tools
were rustc 1.100.0 and Python 3.14.5.

## Operator boundaries

Stage the two YAML files, refs and policy.py under /opt/skifflet-v0210
on each guest. Use root-owned, immutable-to-workloads inputs, no .env,
no overrides and no other project. Load the archive on the Docker guest
only. Keep Docker API access on its root-only Unix socket.

On the Skifflet guest install the Linux CLI and engine built from this
revision. Build the two helpers separately with
`cargo build --release --locked -p skifflet-init --target x86_64-unknown-linux-musl`.
Use the static skifflet-init and skifflet-net from that target. Stage
the flat blobs directory, crates/engine/prepare.py and images.json with
the four executables. Use mode 0555 for executables and 0444 for inputs.
In that directory run `python3 -IB policy.py` as the unprivileged builder
and review the proposed policy before installing it as hub.json.
Only the two input hashes in policy.py are in scope. Inspect the
revision hashes, users, environment keys, IPC digest and grants.

The only portable secret form accepted here is a literal
`/run/skifflet-v0210-credentials/<name>-one/<name>` source. Operator grant
version `one` must match. The CLI and engine reject relative paths,
aliases, alternate directories and additional file options. The engine
derives the bind source from the grant, pins directory and file identity,
and mounts one dedicated directory read-only. Docker binds the file.
The secret bytes come from the lab operator outside the Compose model.
Separate external grants continue to use the operator's selected version.
