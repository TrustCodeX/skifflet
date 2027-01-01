# Hosted site admission, lab validation and recovery

**Blocked for customers.** See the [remaining launch gates](acceptance.md).

The local checks below cover [ADR 0083](../../docs/adr/0083-hosted-site-boundary.md).
The [paired guest trial](paired/README.md) used distinct real OCI inputs
and a revised engine. Its [observations and limitations](paired/REPORT.md)
cover isolation and resource pressure. For recovery after virtual power
loss, compare the [manual-review baseline](power/REPORT.md) with the
[opt-in recovery results](power/RETURN.md). The [clean rebuild](rebuild/REPORT.md)
examines a new installation without access to the old disk. The
[rollback trial](rollback/REPORT.md) follows later writes through a
change of OS, a change of engine and their reversal. The
[two-host trial](failover/REPORT.md) records an interrupted run and a
successful repeat with automatic static-site failover in both directions
after virtual power loss. The [Gateway trial](gateways/REPORT.md)
keeps both guests running and measures client failover when either
Gateway process exits. The [public HTTPS trial](ingress/REPORT.md)
uses one hostname during complete guest loss. Physical parent loss
remains untested. The [private order trial](writes/REPORT.md) checks
write continuity using a mandatory third journal and offline guests.

## Reproduce on a Linux amd64 build machine

Use the locked workspace toolchain with the native engine build prerequisites.
Run from the repository root without launching the controller.

```sh
cargo fmt --all --check
cargo clippy --locked --release --all-targets -p skifflet-cli -p skifflet-engine --features pilot-private-netns -- -D warnings
cargo test --locked --release -p skifflet-cli hosted_site_normalizes
cargo test --locked --release -p skifflet-engine --features pilot-private-netns hub::site::tests
```

The CLI and engine independently compare their model to [normalized.json](normalized.json).
The [policy](policy.json) and [site](site.yaml) use a dummy digest with no
image behind it. Do not grant or fetch it. The pure tests exercise file
shape, controller setting agreement, scope, UID, image configuration,
limits, controller actions and altered project data. They cannot establish
kernel enforcement.

In the original local check the engine and both test binaries cross-compiled for
Linux amd64. Formatting and release Clippy passed. The Linux protocol
requires platform-specific peer credentials. A temporary native harness
on macOS ran 15 isolated tests using the policy, model, limits and CLI
parser sources, including direct equality of the CLI and engine models.
That check only built the Linux test executables. The paired trial ran
the revised Linux subset with real systemd and socket dispatch.

## Provisioner contract

- The operator selects the private network build without trial hooks, a
  fresh private state directory, the existing trusted hub policy file
  containing **only** the hosted_site object, and both
  `SKIFFLET_HOSTED_SITE=1` and `SKIFFLET_OFFLINE=1`. Reject a missing half
  of the pairing, extra job, import, adapter or control modes, or an
  unexpected build. A guest with neither setting nor policy is outside
  this profile. Independently verify the unit, policy and process at boot.
- Bind the approved project and canonical repository/manifest digest to
  the placement record. The controller derives exactly one normalized
  revision and one grant for web. The image must provide numeric UID and
  GID 65532, a native /site entrypoint, no image environment, extra command,
  volumes or image probes. Review the entire image and its provenance.
  The engine supplies only `PATH=/` to satisfy libcontainer validation of
  the absolute entrypoint. These metadata checks cannot detect credentials
  embedded in files.
- Only the exact offline import from pre-staged bytes, scoped catalog
  reads, image reads, information and the exact project's plan, up, ps,
  logs and down are admitted. Use the native root-only local socket.
  Recreate on a fresh guest for revision changes. No operator shell,
  arbitrary command, extra service, user mount or writable root is granted
  to the workload. The baseline still has bounded temporary filesystems.
- Fixed envelope per workload is 500 millicores, 64 MiB and 32 tasks.
  The internal network publishes only 127.0.0.1:18080 to TCP 8080.
  The provisioner must independently deny egress and enforce outer VM
  budgets, disk and log limits. Check actual cgroups, sockets, network,
  mount flags and process credentials before offering a route.

See the [joint acceptance contract](acceptance.md) for the external gates and receipt checks.
