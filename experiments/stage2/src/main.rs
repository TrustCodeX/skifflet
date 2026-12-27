//! Privileged, local-only experiment for one known OCI bundle.
use skifflet_stage2::{host, store};

use anyhow::{ensure, Context, Result};
use sha2::{Digest, Sha256};
use std::{
    env,
    fs::{self, File},
    io::Write,
    os::unix::fs::MetadataExt,
    path::Path,
    sync::{
        atomic::{AtomicBool, Ordering},
        mpsc::RecvTimeoutError,
    },
    time::Duration,
};
use store::{Intent, Store};

static STOP: AtomicBool = AtomicBool::new(false);
extern "C" fn finish(_: i32) {
    STOP.store(true, Ordering::Relaxed);
}

fn token(value: &str) -> bool {
    value.len() == 32
        && value
            .bytes()
            .all(|c| c.is_ascii_digit() || matches!(c, b'a'..=b'f'))
}

fn digest(file: &str) -> Result<String> {
    Ok(format!("{:x}", Sha256::digest(fs::read(file)?)))
}

fn validate(req: &Intent) -> Result<()> {
    ensure!(
        token(&req.run)
            && token(&req.workload)
            && token(&req.invocation)
            && token(&req.reserved_instance)
            && req.unit == format!("skifflet-{}.service", req.invocation)
            && req.revision == "stage2-v1"
            && req.service == ["example.test", "lab", "fixtures", "numbered"],
        "unsupported request"
    );
    ensure!(
        fs::read_to_string("/proc/sys/kernel/random/boot_id")?.trim() == req.boot,
        "boot changed"
    );
    let config = include_str!("../../stage1/config.template.json")
        .replace("@ID@", &req.invocation)
        .replace("@MODE@", "term");
    ensure!(
        fs::read_to_string("bundle/config.json")? == config
            && digest("bundle/config.json")? == req.config
            && digest(host::LAUNCHER)? == req.binary
            && digest(host::FIXTURE)? == req.fixture
            && digest("bundle/rootfs/fixture")? == req.fixture,
        "unreviewed input"
    );
    Ok(())
}

fn main() -> Result<()> {
    let mode = env::args()
        .nth(1)
        .context("expected launch, recover or post")?;
    let controller = env::var("INVOCATION_ID")?;
    let cwd = env::current_dir()?;
    let id = cwd
        .file_name()
        .and_then(|s| s.to_str())
        .context("work directory")?;
    ensure!(
        token(id)
            && token(&controller)
            && cwd.parent() == Some(Path::new("/var/lib/skifflet-stage1")),
        "unexpected invocation directory"
    );
    for parent in cwd.ancestors() {
        let m = fs::symlink_metadata(parent)?;
        ensure!(
            m.uid() == 0 && m.mode() & 0o022 == 0 && m.is_dir(),
            "unsafe directory"
        );
    }
    if mode == "post" {
        let mut f = File::create_new(format!("controller-{controller}"))?;
        for key in ["SERVICE_RESULT", "EXIT_CODE", "EXIT_STATUS"] {
            writeln!(f, "{key}={}", env::var(key)?)?;
        }
        f.sync_all()?;
        File::open(".")?.sync_all()?;
        return Ok(());
    }
    ensure!(mode == "launch" || mode == "recover", "unsupported action");
    let lock = File::open(".")?;
    lock.try_lock()?;
    let req: Intent = serde_json::from_slice(&fs::read("intent")?)?;
    ensure!(id == req.invocation, "wrong working directory");
    validate(&req)?;
    ensure!(
        unsafe { libc::signal(libc::SIGTERM, finish as *const () as usize) } != libc::SIG_ERR,
        "cannot register SIGTERM"
    );
    let new = mode == "launch";
    let mut db = Store::open(&cwd.join("state.db"), new, &req)?;
    let events = host::subscribe(id)?;
    if new {
        host::enumerate(None)?;
        host::launch(&req)?;
    }
    host::enumerate(Some(&req.unit))?;
    let live = host::Live::attach(&req, new)?;
    db.observe(new, &req.reserved_instance, &live.identity, &controller)?;
    while !STOP.load(Ordering::Relaxed) {
        match events.recv_timeout(Duration::from_millis(100)) {
            Err(RecvTimeoutError::Disconnected) => anyhow::bail!("manager subscription lost"),
            _ => live.verify(&req)?,
        }
    }
    Ok(())
}
