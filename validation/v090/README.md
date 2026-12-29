# Public Docker Hub images · Linux 0.9.0-dev.1

A trusted operator can admit new public repositories without rebuilding
Skifflet or supplying a manifest inventory. The operator installs one local
policy for the entire deployment. The public alpha package and the Mac
prototype are unchanged. See the [guest results](RESULTS.md).

## Choose a policy before starting the controller

Install one of these JSON files as `/opt/skifflet-v090/hub.json` with owner
root, group root and mode 0444. Use a fresh deployment with no `oci.json`.
The controller records policy identity with its ledger. Treat changes as
new deployments. Omitting the file keeps the [reviewed mode](../v080/README.md).
Invalid or mixed policies fail closed.

| Field | [Public trial](public.json) | [Restricted trial](restricted.json) |
| --- | --- | --- |
| repositories | Any supported public Hub repository | Only `library/hello-world` |
| require_digest | Tags or platform digests | Platform digest required |
| allow_defaults | Explicit command required | Image default allowed |
| allow_commands | Literal replacement arguments | Replacements denied |
| allow_terminal | Local interactive shell enabled | PTY denied |

All fields are required. Use a list of 1–32 exact names such as
`["library/alpine", "team/tool"]` or the single wildcard `["*"]`.
A short official name maps to `library/NAME`. An omitted tag maps to
`latest`. Only Docker Hub is supported. An optional `docker.io/` prefix
is accepted. Digests identify the Linux amd64 platform manifest.

**Use the wildcard only in a disposable guest.** Any image can execute
code, including an interpreter. Command permission can include `sh -c`.
Disabling the PTY removes interactive attachment. It cannot prevent an
image from implementing a shell. Requiring a digest selects exact content
but does not certify its publisher. Review inputs independently. Do not
place credentials or sensitive data in images, arguments or outputs.
The local control socket remains restricted to root. Workloads run as
65532:65532, with no capabilities, no new privileges, seccomp, a private
network namespace, a read-only root and private scratch. The public mode
does not provision Compose projects, host binds, volumes or published ports.

## Try a new command

The examples assume an authorized operator inside a disposable Linux
guest with the public trial policy, the matching CLI on PATH and the
controller running. Check the effective settings with `skifflet info`.

```sh
skifflet pull alpine:3.22
skifflet pull alpine:latest
skifflet pull busybox:1.37.0-musl
skifflet images
skifflet image inspect docker.io/library/alpine:3.22
```

Verify each selected digest. After withdrawing registry access, start the
offline controller with the same files and ledger.

```sh
skifflet run alpine:3.22 sh -c 'echo "uid=$(id -u)"; exit 37'
skifflet run busybox:1.37.0-musl printf '%s/%s' new command
skifflet run alpine echo '$(id)' 'a b' --json
skifflet run -it alpine sh
```

The first example intentionally exits with status 37. The third passes
literal arguments, including `--json`. No host shell is invoked by the
engine. The CLI preserves the image Entrypoint and replaces Cmd. Use
`--request KEY -- COMMAND ARG` after the image for a durable receipt.
Foreground output remains a bounded post-exit journal snapshot. Long jobs
may outlive the foreground wait. The [terminal limits](../v080/README.md#what-the-commands-mean)
still apply.

In a separate restricted deployment, use the reviewed digest in both
phases. Pull online and run offline.

```sh
image=hello-world@sha256:d1a8d0a4eeb63aff09f5f34d4d80505e0ba81905f36158cc3970d8e07179e59e
skifflet pull "$image"
skifflet run "$image"
```

## Scope and failure behavior

- The importer handles OCI and Docker schema 2 descriptors for supported
  Linux amd64 images. It accepts one matching platform in an index or a
  direct manifest. Registry authentication is anonymous and scoped to the
  selected repository. The caller cannot supply a URL or a token.
- Each explicit public pull checks remote content, including on a warm
  cache. This implementation downloads and validates a fresh candidate
  even on a cache hit. The cached flag reports reuse of the installed
  root. A failed refresh preserves the previous binding. Runs never pull.
- Each controller holds up to eight distinct immutable bindings, including
  retired entries until restart. Each manifest has a single source binding.
  Conflicting aliases and moved tags fail. Remove a retired image and
  restart the controller before reusing its slot. The ledger retains
  earlier invocation digests. A referenced image cannot be removed.
- The importer accepts up to four gzip layers, 5 MiB each, 10 MiB compressed
  in total, 16 MiB expanded, 1,024 archive entries and a 64 KiB config.
  It refuses unsupported metadata, special files and unsafe links. Launch
  requires a supported amd64 ELF program, compatible user, working directory
  and environment. Script entrypoints, general Dockerfile semantics, private
  registries and large images remain outside this build.
- A replacement vector has at most 32 entries, 256 bytes per entry and
  1,024 serialized bytes in total. Control characters and reserved leading
  engine options are refused. Workloads retain the two-job limit, one job
  per digest, 64 MiB and 32 tasks each.

## Reproduce the automated guest checks

Use the [previous trial prerequisites](../v080/README.md#reproduce-the-trial)
in a fresh disposable Debian 13 amd64 VM. Replace the v080 deployment name
with v090. Build this revision, including the static helpers. Install
`skifflet`, `skifflet-engine`, `skifflet-init` and `skifflet-net` as root,
mode 0555. Install [prepare.py](../../crates/engine/prepare.py),
[images.json](../../crates/engine/images.json), [trial.py](trial.py),
the selected hub.json, the temporary hosts file and guest.py as root, mode
0444. Generate guest.py from the existing guest harness on the build host.

```sh
sed 's/skifflet-v080/skifflet-v090/g' validation/v080/trial.py > guest.py
```

1. Use a new state directory for each policy. Leave
   `/var/lib/skifflet-v090` absent before the first phase. Compare the
   expected digests in the harness with independently fetched registry
   descriptors before execution. Those expectations are test data only.
2. Under the [temporary registry restrictions](../v080/README.md#reproduce-the-trial),
   run `sudo python3 -IBu /opt/skifflet-v090/trial.py pull`. Restrict the
   importer UID to HTTPS, give the entries a 120-second expiry and remove
   them on success or failure. The harness never edits the firewall.
3. Confirm full firewall restoration. Run
   `sudo python3 -IBu /opt/skifflet-v090/trial.py run`. This phase checks
   restored bindings, launches offline, collects jobs, retires the images
   and reopens the controller to check historical receipts.
4. Preserve the private evidence and repeat in a fresh deployment for
   the other policy. Never replace a policy in a running deployment.
