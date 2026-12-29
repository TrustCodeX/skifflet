# Offline OCI execution · Linux 0.7.0-dev.1

Two fresh deployments in a disposable Debian 13 amd64 guest passed the
[trial](trial.py). The CLI, controller, static helpers and importer stayed
unchanged. The build host assembled the synthetic image after compiling
the binaries. The second deployment changed the added file's tar timestamp,
producing a different manifest with the same normalized tree.

| Evidence | First deployment | Second deployment |
| --- | --- | --- |
| Engine SHA-256 prefix | `733844565857d49e` | `733844565857d49e` |
| CLI SHA-256 prefix | `1628ec0341c051d0` | `1628ec0341c051d0` |
| Importer SHA-256 prefix | `879f2db04f36854b` | `879f2db04f36854b` |
| Synthetic manifest prefix | `d2747383ca3ecebe` | `bd98751c9ae81280` |
| Synthetic tree prefix | `2d9a1e7bf288ce80` | `2d9a1e7bf288ce80` |
| Resolved and cleaned attempts | 9 of 9 | 9 of 9 |

## Process observations

- The official BusyBox image used a PATH lookup and read-only applet
  aliases. Echo preserved a single argument containing a space. Running
  id reported UID 65532.
- The official Alpine image also reported UID 65532 through its symlinked
  executable. The trial used a digest reference distinct from the legacy
  Alpine alias.
- The synthetic image used Alpine as its first layer. With no CLI override,
  the runtime executed `/bin/busybox cat message` from /work and logged
  `created after compilation`. Replacing Cmd with pwd retained the entrypoint
  and reported /work. The environment contained exactly PATH=/bin and
  TRIAL=layered. The false applet returned exit code 1 through wait.
- Two sleep jobs ran together with distinct network namespaces and no
  interface beyond loopback. Live checks confirmed a read-only root,
  UID 65532, zero effective capabilities, no new privileges and seccomp.
  All attempts recorded 64 MiB, 32 tasks and half a CPU.

## Rejection and lifecycle checks

A corrupt layer failed before publication. An unknown digest, unapproved
default, unapproved shell and volume request were refused. Cold imports
and subsequent cache hits matched the reviewed descriptor chains.
Replaying the same request preserved its identity. Changing its arguments
conflicted. A third simultaneous job and removal of referenced images
were blocked. Historical inspection and receipt replay continued to work
after removal. Fresh runs against retired images were rejected.

Each deployment ended with SQLite integrity intact, empty image inventory,
no residual runtime entry, workload process, controller, watchdog or
service cgroup. Guest links, routes, network namespaces and firewall
matched their initial snapshots.

The guest ran 41 workspace and 11 historical alpha Rust tests per round.
The build host passed 12 Python importer tests, formatting, lint, workspace
Clippy with warnings denied and the historical catalog build check.
The final [candidate generator](admit.py) independently reproduced the
second policy from the local blobs and request list.

The observed sample covers two public images and one synthetic application.
It does not measure production reliability, performance, arbitrary image
support or publisher provenance. No release or package was published.
