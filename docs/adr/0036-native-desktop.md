# ADR 0036 · Offer a standalone Rust desktop client for macOS and Linux

**Status** Proposed · **Date** 2026-12-28

## Context

A developer should be able to inspect a running project and see which
consumers could lose service before stopping a replica. A headless host
must remain operable without a window system. Closing a dashboard should
have the same effect on workloads as closing a read-only CLI session.

## Decision under review

Distribute **Skifflet Desktop** as an [optional package](0037-cross-platform-packaging.md).
Use a single Rust application for macOS and Linux. Evaluate
[Iced](https://github.com/iced-rs/iced) first, with
[egui](https://github.com/emilk/egui) as the comparison. Keep toolkit
dependencies out of the engine, CLI and [Rust SDK](0034-public-api-and-rust-client.md).

Run as the signed-in user. Use the SDK and documented API exclusively for
engine operations. Never invoke the CLI, read the ledger, inspect runtime
directories, open a Docker socket or manage systemd directly. On macOS,
use the separate [manager API](0035-persistent-macos-vm.md) for VM settings
and power actions. Keep these controls absent on native Linux.

### Start with observation

| View | Evidence and behavior |
| --- | --- |
| Overview | Show the selected engine, connection, boot epoch, resource usage, sample time and unavailable metrics. |
| Projects and containers | Group by project and service. Distinguish a stopped container from a live invocation. Show bounded logs and explicit gaps. |
| Images, volumes and networks | Display verified identity, attachment owners, published addresses and conflicts when advertised. |
| Catalog and impact | Select a consumer and interface. Show the affected route, evidence age, uncertainty and whether the scenario is synthetic. |

Show a disconnected snapshot as stale. Bound memory and refresh rates.
A slow display must release subscriptions without blocking supervision.
A simulated drain never issues a stop or changes a route.

### Add controls by capability

Keep read-only access useful on its own. Require explicit permissions for
start, stop, removal, interactive terminals and settings changes. Show the
engine, target identity and consequences before a destructive action.
If a replica has been replaced, require a refresh and a new decision.
After a lost reply, retrieve the receipt before offering another action.

Keep display preferences local. Submit versioned engine settings through
the API with the observed revision. Show applied, pending restart and
rejected values separately. Editing VM CPU, memory or disk limits must
explain any required shutdown. Never restart silently or persist secrets
in preferences, logs or diagnostic exports.

## Alternatives and consequences

A web frontend could reuse browser components but adds another rendering
stack. Compare the two Rust toolkits on keyboard navigation, screen reader
support, text selection, high DPI, large lists, idle CPU and memory on
both platforms. Defer the toolkit choice if neither meets the review criteria.
Removing Desktop must leave CLI operation and settings intact.

## Validation and rejection criteria

Compare the same replica in the CLI and GUI. Replace it while a stop
dialog is open. Race two settings edits and disconnect during a log stream.
Verify stale state, conflict reporting and the absence of unintended writes.
Quit and uninstall Desktop with a running workload. Reject any need for
a privileged GUI, direct state access, hidden restart or changed workload
lifetime. Repeat on a headless engine with no graphical libraries installed.

## Outcome

Open for review. No toolkit has been selected and no desktop package is
included in the Linux alpha or Mac prototype.
