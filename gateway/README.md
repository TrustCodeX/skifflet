# Skifflet Gateway 0.39 development preview

An independent consumer of native Compose catalog evidence for the
[private HTTP pilot](../docs/adr/0081-independent-rust-gateway.md).
The gateway is a separate Rust executable with its own Cargo workspace
and lockfile. Changing it leaves the controller's deployment hash alone.
It has no access to the engine socket, Compose files or workload ledger.

## Build and test

Run these in the gateway directory. The isolated test uses Python 3,
OpenSSL 3 and ephemeral TCP ports on IPv4 loopback. Set the OPENSSL
environment variable if the executable is outside PATH.

```sh
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
cargo build --locked --release
python3 -I tests/loopback.py target/release/skifflet-gateway
```

The test creates temporary credentials, exercises both mTLS paths,
refuses a mismatched peer name and checks admission, round-robin routing,
invalid payloads, bounded retry, loss of both peers, recovery and probe
failure. The certificates disappear when the test exits.

For the approved persistent edge, review the [systemd handoff and recovery
procedure](systemd/README.md) before changing the serving listener.

## Operator contract

Use a dedicated unprivileged service. Provide these four files through
the service manager's credentials directory. Keep the source files
operator-owned. The binary reads CREDENTIALS_DIRECTORY at startup.

| File | Purpose |
| --- | --- |
| gateway.json | One approved route and two enrolled relay identities in [example.json](example.json) |
| identity.crt | Gateway client certificate chain in PEM format |
| identity.key | Matching PEM private key |
| peers.crt | Exactly two distinct, directly trusted relay leaf certificates in PEM format |

Replace the example names, addresses and synthetic image digest with
values verified by the operator. The listener must be 127.0.0.1 on an
unprivileged port. Peer addresses must be distinct numeric endpoints on
loopback, private IPv4 networks or the shared address range. Use a host
egress policy restricted to those peers. The gateway uses the configured
DNS names for TLS identity checks without name resolution. It requires
TLS 1.3, client authentication, standard certificate validation and a
matching pinned leaf. No system trust store or proxy settings are used.

Only A and B, the synthetic Pulse response schema, the pulse/http
interface, the configured image and the publisher's fixed local binding
are supported. The operator maps a single local path to the relay's
/pulse GET. Configuration changes require restart and fresh admission.

| Local GET | Behavior |
| --- | --- |
| Configured route | Alternate among eligible peers and retry on the other eligible peer at most once |
| /health | Exercise the same caller path without advancing the rotation |
| /catalog | Local view of instances, revisions, membership and eligibility |
| /status | Per-peer probes, streaks, errors and requests plus retry and unavailability counts |
| /metrics | Prometheus text using the pilot's pulse_catalog_member and pulse_ha_* series |

Restrict access to the loopback listener to trusted local users. It has
no user authentication. Request headers, query strings and arbitrary
destinations are never forwarded. One request per connection, 32 active
connections, 2 KiB headers, 2 KiB reports and 512-byte application replies
bound the trial. A relay call has a 2.5 second deadline. Synthetic reads
may increment a counter twice on retry. Do not use this for mutations.

## Admission

Each relay has an independent polling task. Fetch the authenticated peer's
catalog every five seconds after the previous cycle. Only complete
snapshots in the expected scope qualify. Verify the binding against its
invocation. A lease lasts at most 15 seconds from observation, with a
monotonic deadline as well as the sender timestamp. Keep clocks synchronized.
Older or identical reports cannot refresh a lease. A conflicting cursor
requires a newer valid report. The receiver tracks up to 256 instance
identities per process and rejects reuse of retired identities.

The caller must separately confirm two consecutive successful HTTP probes.
Probes expire after 13 seconds. Failures and binding changes reset admission.
A healthy report alone cannot qualify a path. Return 503 when both paths
are unavailable. Restarting the process discards admission and retirement
history. A single gateway remains a single point of failure.

## Static guest qualification

[ADR 0089](../docs/adr/0089-two-host-failover.md) uses a separate test
build with `cargo build --locked --features static-lab`. It adds one
loopback-only contract. Set service to `web`, route to `/site`, image
to the paired A static manifest and `site_revision` to the verified
64-character service revision. Keep two distinct authenticated peers.
Both probes and reads require the exact node, current instance and
fixture content. The returned JSON envelope includes the serving owner.
The default binary rejects this configuration. Keep the lab build and
credentials separate from the pilot.
