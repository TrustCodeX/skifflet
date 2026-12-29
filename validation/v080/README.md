# Reviewed Hub tags and a local Linux terminal

[ADR 0046](../../docs/adr/0046-linux-tags-and-terminal.md) extends the
[digest trial](../v070/README.md) with names, foreground commands and a
private PTY. This is a Linux amd64 developer build. The public alpha
package and Mac prototype do not include these commands.

## Try the reviewed images

Use a fresh, isolated guest prepared as below. The operator needs root
access to the local controller. The workloads run as UID/GID 65532. With
the online controller running and the CLI on PATH, pull both explicit tags.

```sh
skifflet pull alpine:latest
skifflet pull busybox:1.37.0-musl
skifflet images
skifflet image inspect docker.io/library/alpine:latest
```

Stop the online controller, withdraw registry access and start the offline
controller with the same deployment and ledger. For a manual session, use
a foreground terminal. The automated trial manages these phases separately.

```sh
skifflet run alpine:latest echo "Hello Skifflet"
skifflet run busybox:1.37.0-musl id -u
skifflet run -it alpine sh
```

At the prompt try `id -u`, `tty`, `stty size` and `sleep 30`. Press Ctrl+C
to interrupt sleep. Use `exit 42` to return that status to the caller,
Ctrl+D to log out or Ctrl+] to abort. The shell has no external network,
no shared directories and a read-only root with private scratch space.

## What the commands mean

- The [deployment policy](oci.json) maps each official repository and tag
  to a reviewed platform digest, size, tree and literal replacement vectors.
  An explicit tag pull always checks the registry index. An offline refresh
  fails and leaves the old binding usable. A tag move requires a new review.
  The worker downloads anonymously. The controller validates the binding
  before publication. Neither the caller nor the image chooses a registry.
- Foreground commands use local content only. The short form `alpine`
  expands to `alpine:latest` in this syntax. Use explicit tags for pulls,
  inspection, removal and automation. Bare legacy names retain their old
  meaning outside the foreground syntax. The API records the immutable
  revision. The explicit `--request KEY` form still returns a durable receipt.
- Batch output is a bounded journal snapshot after completion. It can omit
  lines or mix stdout and stderr. Use the receipt interface for longer jobs.
  A foreground command waits up to 15 seconds for completion and another
  15 seconds for cleanup. A timeout reports the invocation to inspect.
- Interactive access requires a separate terminal operation and an
  explicit shell grant. That grant permits arbitrary shell input within
  the guest workload. Do not treat the batch command list as a shell
  sandbox. Only Alpine has this grant. There is no remote attach.
- The CLI receives a PTY master through a private Unix socket. A file lock
  ties the invocation to its local owner. The controller requests stop and
  cleanup on lock loss. The service manager imposes a ten-minute ceiling.
  The client caps input at 256 KiB and output at 1 MiB. Display is limited
  to printable ASCII and basic whitespace or cursor movement. Full-screen
  applications and UTF-8 display are outside the preview. A forcibly killed
  client cannot restore local settings. Use `stty sane` if necessary.

## Reproduce the trial

Use a disposable Debian 13 amd64 VM with systemd, nftables, cgroup v2,
libseccomp, Python 3.13, iproute2, util-linux, no swap and no other
Skifflet services. Reserve UIDs 65530 through 65532. Keep normal guest
egress blocked. Build the release binaries and run the same Rust and
Python checks as in the [previous trial](../v070/README.md#reproduce-the-automated-trial).
Use only the binaries built from this revision.

Install the following root-owned files in a fresh `/opt/skifflet-v080`
(mode 0755). Leave `/var/lib/skifflet-v080` absent. Do not reuse any
earlier deployment or transfer personal Docker configuration.

| Mode | Files |
| --- | --- |
| 0555 | skifflet, skifflet-engine, static skifflet-init and skifflet-net |
| 0444 | [trial.py](trial.py), [oci.json](oci.json), [prepare.py](../../crates/engine/prepare.py), [images.json](../../crates/engine/images.json) |
| 0444 | hosts with independently resolved public IPv4 addresses for the three destinations below |

1. Review the policy and confirm the current linux/amd64 descriptors. The
   build host can regenerate candidate tree hashes with [admit.py](../v070/admit.py)
   using the exact pinned blobs and command lists. Review the Hub and shell
   fields separately. Stop if the registry no longer serves these pins.
2. Record the guest firewall baseline. Use an external, time-limited lab
   rule allowing only UID 65531 to use TCP 443 to the reviewed addresses of
   auth.docker.io, registry-1.docker.io and production.cloudfront.docker.com.
   Restrict replies to established connections. The controller unit binds
   the hosts file privately. Keep guest DNS blocked.
3. Run `sudo python3 -IBu /opt/skifflet-v080/trial.py pull`. Remove the
   temporary rules even on failure and compare the firewall with its baseline.
   The repository script does not administer the firewall.
4. Only after confirming withdrawal, run
   `sudo python3 -IBu /opt/skifflet-v080/trial.py run`. The second controller
   runs with offline imports and an IP deny policy. The trial removes the
   images and stops the controller. Preserve the private ledger for review.

The [results](RESULTS.md) describe the recorded trial and its limits.
