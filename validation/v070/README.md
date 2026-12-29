# Linux 0.7.0-dev.1 · Run a reviewed OCI image by digest

This preview adds an offline execution path to the native CLI and Unix
API. New images use a deployment file. No image name, file selection or
application command has to be added to the engine. See
[ADR 0045](https://github.com/TrustCodeX/skifflet/pull/68) and the
[guest results](RESULTS.md).

## How the process is selected

The [operator policy](../../crates/engine/src/oci.rs) associates each
Linux amd64 platform manifest with its expected size, normalized tree
digest and permitted command replacements. The controller derives the
following settings from the verified config blob.

| Image input | Runtime behavior |
| --- | --- |
| Entrypoint | Retain the literal prefix of the argument vector. |
| Cmd | Append defaults or replace them with the explicitly admitted CLI arguments. |
| Env | Use literal key/value entries from the image. Search the image PATH for a bare program name. |
| WorkingDir | Validate the directory inside the image. An empty value defaults to /. |
| User | Run as 65532:65532. Reject incompatible explicit identities. |

The engine checks the target inode separately from the applet name.
This allows a multicall binary to distinguish invocations such as
`/bin/echo` and `/bin/id`. No implicit shell, host PATH, registry login
or image-specific init is involved. The application runs directly as PID 1.

## Run the lab example

Use a fresh v070 guest with the reviewed files staged as described below,
the private controller running with `SKIFFLET_OFFLINE=1` and the matching
CLI on PATH. Run these commands as an authorized operator inside the guest.

```sh
image=$(python3 -c 'import json; print(json.load(open("/opt/skifflet-v070/cases.json"))["layered"])')
skifflet pull "$image"
skifflet image inspect "$image"
skifflet run "$image" --request sample
```

Use the returned invocation ID for `skifflet wait ID`, `skifflet logs ID`,
`skifflet inspect ID` and `skifflet rm ID --request remove-sample`. The
default command prints `created after compilation`. Try a replacement
after cleanup.

```sh
skifflet run "$image" --request directory -- pwd
```

The image entrypoint stays in place. The second command prints `/work`.
Wait and clean up the second invocation before `skifflet rmi "$image"`.
Repeating a previously committed request returns its old receipt.

## Admit another image with data alone

On an unprivileged build host, use a trusted local directory of immutable
OCI blobs named by bare SHA-256. Use an independently verified platform
manifest digest. An OCI image index or a tag is insufficient. Review the
image, arguments, defaults, environment and entrypoint before approval.
Keep secrets out of images, arguments and the ledger.

For example, the following requests.json allows two command replacements
for the BusyBox platform manifest used in the trial.

```json
{
  "oci@sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a": [
    ["echo", "generic busybox"],
    ["id", "-u"]
  ]
}
```

An empty argument vector `[]` **inside** the command list authorizes the
image defaults. Leave it out to require a replacement. Each admitted
vector must resolve to a supported executable. Use a fresh output file.

```sh
python3 -B validation/v070/admit.py layout/blobs/sha256 requests.json oci.json
```

The [candidate generator](admit.py) checks the descriptor chain and
computes the normalized tree hash without executing the image. Its output
does not establish publisher trust. Independently review the candidate
and install it with only the referenced blobs in a fresh deployment.
The controller rechecks the tree, config and authorized processes before
publication. Policy identity belongs to the deployment. Do not replace
the file under a live controller or reuse a previous ledger.

## Reproduce the automated trial

Use a disposable Debian 13 amd64 VM with systemd, cgroup v2, libseccomp,
iproute2, util-linux, nftables and Python 3.13. Keep swap off, egress
restricted, UIDs 65530 through 65532 idle and other Skifflet units stopped.

Build first on Linux amd64 with Rust, libseccomp development files and the
musl target. Record the binary hashes before creating the synthetic image.

```sh
cargo build --locked --release -p skifflet-engine -p skifflet-cli
CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER=rust-lld cargo build --locked --release -p skifflet-init --target x86_64-unknown-linux-musl
cargo test --locked --release --workspace
cargo test --locked --release --manifest-path experiments/stage9/Cargo.toml --features alpha
(cd crates/engine && python3 -B -m unittest test_prepare)
```

Use [stage.py](stage.py) on the unprivileged build host. It retrieves the
two public pinned manifests and their blobs, then creates a new two-layer
image. Pass `--offline PATH` to use existing blobs. The output directory
must be new.

```sh
python3 -B validation/v070/stage.py /tmp/oci-trial
```

Install these files as root in `/opt/skifflet-v070` with directories mode
0755. Keep `/var/lib/skifflet-v070` absent before running the trial.

| Mode | Files |
| --- | --- |
| 0555 | skifflet, skifflet-engine, static skifflet-init and skifflet-net |
| 0444 | [trial.py](trial.py), [prepare.py](../../crates/engine/prepare.py), [images.json](../../crates/engine/images.json), generated oci.json and cases.json |
| 0444 | Contents of the dedicated blobs directory under blobs/ |

Use `sudo python3 -IBu /opt/skifflet-v070/trial.py` instead of the manual
session. The script runs its own controller and substitutes a corrupt copy
of a staged layer for one negative test. It restores the original, removes
the trial images, stops the controller and preserves private ledger
evidence. Never point this trial at a shared blob store.

## Limits

Only reviewed Linux amd64 ELF executables on immutable roots are in scope.
The importer accepts up to four gzip layers, 10 MiB compressed in total,
16 MiB expanded and 1,024 entries. The policy admits up to eight images
and 16 command vectors each. Final-layer hard links to earlier regular
files in that layer become relative aliases for this read-only profile.
The importer rejects unsafe paths, unsupported metadata and special files.

The workload has no external network, capabilities or host shares. Each
job has 64 MiB and 32 tasks. At most two jobs can run, one per digest.
The older named profiles, including the Compose server project, keep
their existing admission rules. This trial does not add general Compose
execution, remote pulls for arbitrary references, writable image roots
or Docker API compatibility.
