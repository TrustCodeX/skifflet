# Linux 0.19.0-dev.1 · Keep a private writable root across retries

ADR 0057 preview on ext4. The controller copies the verified image and
pins the private root by device and inode. Collection moves that tree
into a private generation directory. A retry revalidates immutable
contents, the retained identity and operator sources. Down retires it.
The unprivileged user writes to /state inside the root and to the
separate /work directory. /state is not a mount.

## Reproduction

Start from [the multiple project setup](../v0170/README.md) with an empty
ledger and an unused /srv/skifflet-v0160 path. Create a root-owned parent
with mode 0755 and one new output directory with UID and GID 65528 and
mode 0700. Save `stat -c '%d %i' /srv/skifflet-v0160/output` in
../output.pin relative to the policy staging directory.

Build the v0.16 inventory fixture with `images.build(base, out, "inventory",
seed=True)`. This adds records/origin to the verified image. Install
the resulting blobs and replace the second line of refs after generating
base.json. The tested inventory digest was
`sha256:9b76af2a70e1d0422fb9304472c07200c3784d76a18b1165ca3c4c634dcf7fc5`.
Generate the candidate using `python3 -IB storage.py generate < base.json`
and review all revision grants and the output identity. Install the reviewed
models, scripts and policy as before. Only on this disposable guest, run
`python3 -IBu storage.py`. The script temporarily substitutes the empty
output directory and restores the original before positive tests.

## Results

Two generations of alpha each wrote four markers and failed once. Both
retries kept the original root inode and /state/x. Each invocation started
with empty 1 MiB tmpfs storage. The second generation received a fresh
root, the same named volume and the same export directory. The source
image hashes and host ownership did not change.

A second writer was refused. Another project using the same volume key
received an independent read-only volume with nocopy and no image seed.
The populated volume retained its initial file. A stale removal ID failed.
The script retired only the verified synthetic files and volumes. Five
attempts were clean. The VM network snapshot matched the baseline.

This profile permits single-component named targets, flat seed directories
(up to 64 regular files and 1 MiB), one pinned writable output and a fixed
tmpfs size. It checks free space before allocating copies. Verification
limits on flat mutable files are not running filesystem quotas. Live disk
exhaustion and interrupted population are outside this guest result.
