#!/bin/sh
# Run the host-independent Rust sources directly. Never start a controller.
set -eu
cd "$(dirname "$0")/../.."
mkdir -p target/cloud-policy-tests
cd target/cloud-policy-tests
cat > Cargo.toml <<'TOML'
[workspace]
[package]
name = "cloud-policy-tests"
version = "0.0.0"
edition = "2021"
[lib]
path = "lib.rs"
[dependencies]
anyhow = "1"
serde = { version = "1", features = ["derive"] }
serde_json = "1"
rusqlite = { version = "=0.32.1", features = ["bundled"] }
TOML
cat > lib.rs <<'RUST'
#[path="../../crates/client/src/launch.rs"] pub mod api;
pub use api::{Launch, cpu, valid_name};
#[path="../../crates/client/src/compose.rs"] pub mod compose;
#[path="../../crates/engine/src/managed.rs"] pub mod managed;
#[path="../../crates/engine/src/delegated_limits.rs"] pub mod delegated_limits;
RUST
cp ../../Cargo.lock Cargo.lock
CARGO_INCREMENTAL=0 CARGO_PROFILE_TEST_DEBUG=line-tables-only cargo test --offline --lib
