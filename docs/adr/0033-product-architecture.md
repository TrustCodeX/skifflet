# ADR 0033 · Separate the Linux engine from optional product components

**Status** Proposed · **Date** 2026-12-28

## Context

The [Linux alpha](0031-linux-alpha-package.md) packages several roles in
one executable. The [Mac experiment](0015-macos-linux-guest.md) owns a VM
for one session. A developer who closes a window expects a database to
keep running. An operator installing a headless server should have no
desktop or VM dependency. Both need the same answer about who started a
workload and what survived a crash.

## Decision under review

Build the same Rust engine for each supported Linux architecture.
Run it directly on Linux or inside the [Mac guest](0035-persistent-macos-vm.md).
Keep one [controller](0020-integrated-rust-engine.md) per engine and one
writer for its lifecycle ledger. Retain the short-lived launcher, embedded
Youki and systemd supervision. A client may disappear between any two
requests.

| Component | Responsibility | Required for a native start |
| --- | --- | --- |
| Linux engine | Authorize, persist intent, reconcile resources, launch and recover attempts | Yes |
| [CLI and Rust client](0034-public-api-and-rust-client.md) | Select an engine, submit typed requests and present results | Any authorized native client suffices |
| [Compose planner](0029-compose-project-lifecycle.md) | Normalize files and propose ordered project actions | Only for native projects |
| [Docker adapter](0030-docker-engine-api.md) | Translate supported Docker API requests to native operations | No |
| [Desktop](0036-native-desktop.md) | Observe and configure through documented APIs | No |
| Mac VM manager | Own guest lifetime, host grants and local transport | Only on macOS |
| [Catalog reader](0023-versioned-catalog-reports.md) | Derive scoped views from committed evidence | No |

For a native project, the planner submits a revision and typed actions.
For an original Docker client, the adapter submits individual requests.
Both paths converge at controller admission. Resource preparation belongs
to the engine, including ownership checks and cleanup. Neither path may
bypass policy by selecting a launcher or writing directly to the ledger.

Keep the catalog off the startup path. A client that loses a reader can
still inspect a known invocation. It must mark unavailable impact evidence
as unknown. Keep product roles independent of the
[package layout](0037-cross-platform-packaging.md).

## Alternatives and consequences

A desktop-owned daemon simplifies initial startup but ties service uptime
to a user session. Separate engines for each platform duplicate recovery
logic. Sharing the Linux engine adds an explicit VM boundary and requires
architecture-specific qualification. Disable a failing optional component
independently and retain the native recovery path.

## Validation and rejection criteria

Start a reviewed replica on a headless Linux guest with only the engine
and CLI installed. Repeat in a persistent ARM64 guest with the VM manager.
Attach two clients, stall the reader, quit Desktop and stop the adapter.
Verify the original invocation, Instance, output and exit through the CLI.
Restart the controller and reconcile the same ledger. Measure idle cost
with each optional component absent and present.

Reject a second lifecycle writer, a resident per-container helper, a
required Docker daemon or a change in workload lifetime caused by closing
a client. Compare each host against its own baseline.

## Outcome

Open for review. The [stage 9 observations](../../experiments/stage9/results/README.md)
cover a narrower Linux profile. Product components remain under review.
