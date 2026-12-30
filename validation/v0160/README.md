# Linux 0.16.0-dev.1 · Two applications, one controller build

[ADR 0054](../../docs/adr/0054-compose-service-policy.md) experiment in a
dedicated offline Linux amd64 guest. The public alpha is unchanged.

## Reproduction

Use a new private guest with the [previous prerequisites](../v0150/README.md).
Build the Linux CLI and engine and the static init and network helpers.
Compile ../v0150/billing.rs and inventory.rs into a private staging directory
with these flags, naming the outputs billing and inventory.

```sh
rustc --edition 2021 -D warnings --target x86_64-unknown-linux-musl \
  -C linker=rust-lld -C opt-level=s -C strip=symbols -C panic=abort \
  inventory.rs -o "$stage/inventory"
python3 -B images.py "$verified_blob_directory" "$stage/blobs" > "$stage/refs"
```

Use the pinned PostgreSQL manifest in images.py and its configuration and
layers, each named by its hex digest. Review every output digest and update
the two YAML files if rebuilding changes them. The second image uses just
the Alpine base layer. Both applications include their own executable.
The host never supplies an executable bind.

Stage the binaries, refs, blobs, YAML, public .env files, trial.py,
policy.py and the engine's images.json and prepare.py under
/opt/skifflet-v0160. Generate guest.py from the v0.8 helper at the repo root.

```sh
sed 's/skifflet-v080/skifflet-v0160/g;s/MemoryMax=192M/MemoryMax=2G/g;s|else "IPAddressDeny=any",|else "IPAddressDeny=any", *([] if online else ["IPAddressAllow=127.0.0.1/32 10.42.0.0/24"]),|' validation/v080/trial.py > "$stage/guest.py"
```

From the staging directory run `python3 -IB policy.py`. Inspect both
normalized models, including all arguments, identities, connections, secret
destinations, probes and resource requests, before installing the reviewed
output as hub.json. Never generate grants from untrusted inputs. Install
the files as root, with no write access for workloads or the importer.
Run `python3 -IBu trial.py` as root in the installation directory on a
fresh guest with the registry unreachable and port 18080 unused.

## Guest observations

* Both local digests verified offline. The same four executables ran both
  projects in sequence. Missing or unsafe credentials, a stale grant and
  nine invalid models were refused. No volume appeared during preflight.
* The API waited for database readiness. Two missed checks and recovery
  were observed. The committed amount went from 100 to 200 cents across
  recreation. The trial removed its volume by immutable ID.
* Inventory returned `warehouse:42` using the image user, default arguments,
  inherited health command and ordered public service files. A separate
  Docker Compose v5.7.0 config comparison agreed on override order,
  explicit empty strings and required whole-value interpolation.
* Six clean attempts, matching network snapshots and no synthetic password
  in the audited surfaces. Earlier pilots exposed a parser error with
  missing settings and a missing /dev/null for non-IPC probe supervision.
  Both were corrected before the complete rerun.

The preview has a single private operator socket. Each project grant
covers an exact normalized revision. Users require equal nonzero UID and
GID, health commands use bounded whole seconds and secret versions require
operator-managed immutable sources. This is a bounded compatibility test.
It does not demonstrate arbitrary Compose equivalence or live rotation.
