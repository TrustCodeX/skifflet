//! One Linux binary. The manager owns helper entry points and workload lifetimes.
#[cfg(any(
    not(feature = "stage8"),
    not(feature = "stage4"),
    feature = "arm64-guest"
))]
compile_error!("stage 9 requires the stage 8 amd64 guard alone");
#[cfg(feature = "catalog")]
#[path = "../../stage10/client.rs"]
mod catalog;
mod engine;
mod host;
mod profile;
#[path = "../../stage1/src/main.rs"]
mod launcher;
mod wire;

use anyhow::{ensure, Result};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::os::unix::fs::MetadataExt;
use std::{
    env, fs,
    path::{Path, PathBuf},
    thread,
    time::{Duration, Instant},
};

#[cfg(not(feature = "catalog"))]
const BASE: &str = "/var/lib/skifflet-stage9";
#[cfg(feature = "alpha")]
const BASE: &str = "/var/lib/skifflet-alpha1";
#[cfg(all(feature = "catalog", not(feature = "alpha")))]
const BASE: &str = "/var/lib/skifflet-stage10";
#[cfg(not(feature = "catalog"))]
const BIN: &str = "/opt/skifflet-stage9/skifflet";
#[cfg(feature = "alpha")]
const BIN: &str = "/usr/lib/skifflet/skifflet";
#[cfg(all(feature = "catalog", not(feature = "alpha")))]
const BIN: &str = "/opt/skifflet-stage10/skifflet";
#[cfg(not(feature = "catalog"))]
const SOCK: &str = "/run/skifflet-stage9/control";
#[cfg(feature = "alpha")]
const SOCK: &str = "/run/skifflet-alpha1/control";
#[cfg(all(feature = "catalog", not(feature = "alpha")))]
const SOCK: &str = "/run/skifflet-stage10/control";
#[cfg(not(feature = "catalog"))]
const CONTROLLER: &str = "/system.slice/skifflet-stage9.service";
#[cfg(feature = "alpha")]
const CONTROLLER: &str = "/system.slice/skifflet.service";
#[cfg(all(feature = "catalog", not(feature = "alpha")))]
const CONTROLLER: &str = "/system.slice/skifflet-stage10.service";
const TEMPLATE: &str = include_str!("../../stage1/config.template.json");

fn token(s: &str) -> bool {
    s.len() == 32 && s.bytes().all(|b| b.is_ascii_hexdigit())
}
fn digest(data: impl AsRef<[u8]>) -> String {
    format!("{:x}", Sha256::digest(data))
}
fn boot() -> Result<String> {
    Ok(fs::read_to_string("/proc/sys/kernel/random/boot_id")?
        .trim()
        .into())
}
fn private(p: &Path) -> Result<()> {
    let m = p.symlink_metadata()?;
    ensure!(
        m.is_dir() && m.uid() == 0 && m.mode() & 0o077 == 0,
        "private directory required"
    );
    Ok(())
}

fn main() -> Result<()> {
    let mut args: Vec<_> = env::args().skip(1).collect();
    if env::var_os("STAGE1_ID").is_some() {
        let id = env::var("STAGE1_ID")?;
        ensure!(unsafe { libc::geteuid() } == 0 && token(&id) && args.len() <= 1);
        let dir = Path::new(BASE).join(&id);
        private(&dir)?;
        ensure!(env::current_dir()? == dir);
        let spec: engine::Intent = serde_json::from_slice(&fs::read("intent")?)?;
        ensure!(
            spec.id == id
                && spec.profile == env::var("STAGE1_CASE")?
                && spec.fixture == env::var("STAGE1_FIXTURE")?
        );
        let role = args.first().map(String::as_str).unwrap_or("");
        if role != "cleanup" {
            ensure!(spec.boot == boot()?);
        }
        let cg = fs::read_to_string("/proc/self/cgroup")?;
        let unit = format!("/skifflet.slice/skifflet-{id}.service");
        let expected = match role {
            "" => format!("{unit}/launcher"),
            "stop" | "post" => format!("{unit}/.control"),
            "expire" => format!("/system.slice/s8d{id}.service"),
            "cleanup" | "cancel" => CONTROLLER.into(),
            _ => anyhow::bail!("invalid helper"),
        };
        ensure!(cg.trim() == format!("0::{expected}"));
        return launcher::run(BASE).map_err(|e| anyhow::anyhow!("{e}"));
    }
    #[cfg(feature = "alpha")]
    if args == ["--version"] || args == ["version"] {
        println!("skifflet 0.1.0-alpha.1");
        return Ok(());
    }
    #[cfg(feature = "alpha")]
    if args.is_empty() || args == ["--help"] || args == ["help"] {
        print!("{}", include_str!("../../../packaging/deb/help.txt"));
        return Ok(());
    }
    #[cfg(feature = "alpha")]
    if args == ["doctor"] {
        ensure!(
            std::process::Command::new("/usr/lib/skifflet/preflight")
                .status()?
                .success(),
            "host preflight failed"
        );
        return Ok(());
    }
    if args == ["controller"] {
        ensure!(
            unsafe { libc::geteuid() } == 0
                && fs::read_to_string("/proc/self/cgroup")?.trim() == format!("0::{CONTROLLER}")
        );
        unsafe {
            libc::umask(0o077);
        }
        private(Path::new(BASE))?;
        private(Path::new(SOCK).parent().unwrap())?;
        return wire::serve();
    }
    let json_output = args.last().is_some_and(|x| x == "--json");
    if json_output {
        args.pop();
    }
    wire::client(args, json_output)
}
