# ADR 0019 · Allow bounded Alpine package downloads in a disposable shell

**Status** Proposed · **Date** 2026-12-27

## Context

The [interactive shell](0018-macos-interactive-shell.md) has no outbound
route. Its UID, read-only root and 32,769-byte file limit also prevent
package installation. We want to exercise the image's own `apk add curl`
and then fetch a public test page with the installed binary.

## Decision under review

Reserve `skifflet run --network=alpine -it alpine sh` for one explicit
exception. Keep the original [pinned image](0017-macos-image-commands.md)
and leave all other commands offline. Do not fall back to a broader mode.

- Run as UID and GID 0 inside the container only. Keep the Mac CLI
  unprivileged. Use a writable memory-backed root with an 8 MiB regular
  file limit. Discard all changes on exit. Keep no new privileges, empty
  capabilities, namespace separation, resource budgets and shell deadlines.
  Permit the file operations needed by apk and IPv4 stream clients.
- Bring up only loopback in the private network namespace. Provide a local
  HTTP mirror for the [Alpine repositories](https://wiki.alpinelinux.org/wiki/Repositories)
  and a dedicated test route. Keep the guest free of network adapters,
  external DNS, default routes, host shares and forwarded credentials.
  The application cannot open the guest-to-host transport directly.
- Use a session-scoped [Virtio socket](https://developer.apple.com/documentation/virtualization/vzvirtiosocketdevice)
  between a guest relay and the Mac. The Mac independently selects the
  HTTPS destination from the requested object. Allow only Alpine v3.25
  main indexes and reviewed ARM64 package names needed for curl, plus
  the root page of [example.com](https://www.iana.org/help/example-domains).
  Allow GET only. Never forward caller headers, proxy settings, cookies,
  request bodies or arbitrary URLs. Deny redirects and non-public addresses.
  Limit request size, count, response size and time.
- Keep the image's apk keys and signature checks. Indexes and package
  revisions can change. Require a new review for a different repository,
  package name, image or test destination. Do not cache installations
  or give this experiment authority over host packages.
- Keep the [isolation checks](0006-isolation.md), PTY verification,
  systemd result ownership, cleanup and normal poweroff requirements.
  A failed fetch must stay visible to the operator.

## Alternatives and consequences

NAT would give the VM a route to other hosts. An unrestricted proxy
would give a root shell control over outbound requests. Bundling the
packages at build time would skip the network experiment. The selected
gateway limits requests to a small catalog of public objects. TLS
terminates on the Mac. The shell uses HTTP only over private loopback.
This cannot demonstrate general internet connectivity or end-to-end TLS
from the container.

## Validation and rejection criteria

Check the original shell's UID, read-only root and lack of connectivity.
In the opted-in profile, verify the initial absence of curl, install it
with apk, inspect the resulting package and use curl to fetch the test
page. Reject unknown packages, alternate destinations, path traversal,
forwarded headers, private IPs, redirects and requests beyond the limits.
Verify a fresh boot has no installed curl, the host terminal recovers
and no session VM or listener survives. Reject any broader network path
or bypass of apk trust checks.

## Outcome

Open for review. The [package trial](../../experiments/macos/results/egress.md)
installed curl, fetched the test page and rejected unlisted requests.
A new session had no installed curl. Only the base image was pinned.
The observed package versions can change. This exception grants no
network access to the [Linux alpha](0024-alpha-release-criteria.md).
