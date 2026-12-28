# Restricted Alpine package trial on Apple silicon

On 2026-12-27 a disposable Linux ARM64 guest installed curl through the
image's own apk client. The [package profile](../README.md#install-curl-in-a-disposable-shell)
used the same pinned Alpine 3.25.1 base as the [offline shell](terminal.md).
The base did not include curl. The Mac CLI ran as an ordinary user.

## Reproduce

Start the local build from `experiments/macos`.

```sh
./target/skifflet run --network=alpine -it alpine sh
```

At the package prompt, run

```sh
apk add curl
apk info -e curl
curl --version
curl -fsS http://127.0.0.1:18080/example | grep -o 'Example Domain' | head -1
exit 42
```

Check `echo "$?"` on the Mac. Run the [integration tests](../test_egress.py)
with `SKIFFLET_EGRESS_TEST=1 python3 -B -m unittest -v test_egress`.
The tests need public HTTPS access on the Mac. An empty image cache also
requires Docker Hub access.

## Observations

| Check | Result |
| --- | --- |
| Installation | `apk add curl` returned 0 after the BusyBox trigger completed. The package database contained 25 packages. |
| Linux executable | `apk info -e curl` returned `curl`. The binary reported curl 8.24.0 for aarch64 Alpine Linux with OpenSSL 3.5.10. |
| Allowed request | The installed client fetched the loopback test route and received the live `Example Domain` page. |
| Denied requests | An unlisted path and a package outside the allowlist returned HTTP 403. A direct connection to a documentation IP failed with curl status 7. |
| Identity | The package shell reported UID and GID 0, empty effective and bounding capabilities and `NoNewPrivs` set to 1. |
| Teardown | The shell returned 42 to the Mac. The test observed restored terminal attributes and VM shutdown. A new package session had no curl installed. |
| Offline regression | The default shell retained UID 65532, denied a write under `/etc` and could not use the mirror. |

The live v3.25 main index selected the following revisions. These are
observations from the run. Only the base image is pinned by digest.
A changed dependency set requires a new allowlist review.

| Package | Revision | Package | Revision |
| --- | --- | --- | --- |
| curl | 8.24.0-r0 | libcurl | 8.24.0-r0 |
| brotli-libs | 1.2.1-r0 | c-ares | 1.34.9-r0 |
| libunistring | 1.4.2-r0 | libidn2 | 2.3.8-r0 |
| nghttp2-libs | 1.71.0-r0 | libpsl | 0.21.5-r3 |
| zstd-libs | 1.6.0-r1 | | |

## How the boundary works

The guest observer enters the waiting workload's private network
namespace, checks that only loopback exists, brings it up and binds the
mirror there. It returns to its own network namespace and passes only
the listener to a helper running as UID and GID 65534. The helper
terminates with the session. The shell may open IPv4 stream sockets.
It cannot open a Virtio socket or configure interfaces.

The [guest mirror](../egress.py) accepts short GET requests on
`127.0.0.1:18080`. It forwards an object name over a VM-scoped socket.
The [Mac gateway](../Egress.swift) validates the name independently.
It constructs a new HTTPS request to the approved Alpine CDN or to
`https://example.com/`. The gateway uses the system curl on macOS with
a checked public IPv4 address pinned for the transfer, certificate
verification, no curl configuration, no proxy and no redirects.
No client headers are copied. There is no host TCP listener.
The test exercises HTTPS from the Mac and HTTP over private loopback
from the workload. It does not establish general outbound connectivity.

The first installation exposed two missing writable directories.
The log goes under `/var/log` and the trigger needs `/lib/apk/exec`.
Both are writable in the disposable session. An initial curl call
reported error 27. Permitting `eventfd2` in this profile resolved the
failure with the same 64 MiB workload memory limit. The profile keeps
the image's apk keys and executes the installer without disabling scripts
or trust checks.

## Build identification

The [ADR 0019 proposal](https://github.com/TrustCodeX/skifflet/pull/19)
covers this single interactive profile. The following SHA-256 values
identify the local build tested. Archive timestamps can change on rebuild.

| Artifact | SHA-256 |
| --- | --- |
| Kernel | `e1d28f9ee80d90d3ced63d09ab184607db428608e716b85609dc52b5ae7edef0` |
| Guest initramfs | `f7d6da70d7a45d848b25375b672293d872274ef016eee2034efa75f816c83745` |
| Rust launcher | `6c1408a63195acf3486f2f2140d81a2d250fabaf0885280bda8706da77404f92` |
