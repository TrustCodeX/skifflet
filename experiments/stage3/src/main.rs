//! A deliberately crashable controller for a fixed local short job.
mod ledger;
use anyhow::{bail, ensure, Context, Result};
use ledger::Fault;
use rusqlite::Connection;
use sha2::{Digest, Sha256};
use skifflet_stage2::{
    host,
    store::{Binding, Intent, Store},
};
use std::{
    env,
    fs::{self, File},
    io,
    os::unix::fs::MetadataExt,
    path::Path,
    process::Command,
    thread,
    time::{Duration, Instant},
};

fn token(id: &str) -> bool {
    id.len() == 32
        && id
            .bytes()
            .all(|c| c.is_ascii_digit() || matches!(c, b'a'..=b'f'))
}

fn digest(path: &str) -> Result<String> {
    Ok(format!("{:x}", Sha256::digest(fs::read(path)?)))
}

fn validate(req: &Intent) -> Result<&str> {
    let case = req.service[3].as_str();
    ensure!(
        req.service[..3] == ["example.test", "lab", "fixtures"]
            && matches!(case, "exit0" | "exit42")
            && req.revision == "stage3-v1"
            && token(&req.run)
            && token(&req.workload)
            && token(&req.reserved_instance)
            && token(&req.invocation)
            && req.unit == format!("skifflet-{}.service", req.invocation),
        "unsupported request"
    );
    ensure!(
        fs::read_to_string("/proc/sys/kernel/random/boot_id")?.trim() == req.boot,
        "boot changed"
    );
    let expected = include_str!("../../stage1/config.template.json")
        .replace("@ID@", &req.invocation)
        .replace("@MODE@", case);
    ensure!(
        fs::read_to_string("bundle/config.json")? == expected
            && digest("bundle/config.json")? == req.config
            && digest(host::LAUNCHER)? == req.binary
            && digest("bundle/rootfs/fixture")? == req.fixture
            && digest("/opt/skifflet-stage1/fixture")? == req.fixture,
        "unreviewed bundle"
    );
    Ok(case)
}

fn creation(req: &Intent) -> Result<Binding> {
    let created = fs::read_to_string("created")?;
    ensure!(
        fs::read_to_string("handoff")? == created,
        "handoff conflict"
    );
    let m = ledger::fields(&created)?;
    let get = |key: &str| m.get(key).copied().context("incomplete identity");
    ensure!(
        m.len() == 5
            && get("boot")? == req.boot
            && get("invocation")? == req.invocation
            && token(get("manager")?),
        "wrong attempt"
    );
    let pid: i32 = get("pid")?.parse()?;
    ensure!(
        pid > 1 && get("start")?.parse::<u64>()? > 0,
        "invalid process identity"
    );
    Ok(Binding {
        manager: get("manager")?.into(),
        pid,
        start: get("start")?.into(),
        cgroup: format!("/skifflet.slice/{}/workload", req.unit),
    })
}

fn submit(mut store: Store, req: &Intent, case: &str) -> Result<()> {
    let controller = env::var("INVOCATION_ID")?;
    ensure!(token(&controller), "wrong controller");
    let _events = host::subscribe(&req.invocation)?;
    host::enumerate(None)?;
    host::launch_fixture(req, case)?;
    let limit = Instant::now() + Duration::from_secs(10);
    while !Path::new("handoff").try_exists()? {
        ensure!(
            Instant::now() < limit && !Path::new("result").try_exists()?,
            "handoff failed"
        );
        thread::sleep(Duration::from_millis(5));
    }
    let binding = creation(req)?;
    let proc = format!("/proc/{}", binding.pid);
    let stat = fs::read_to_string(format!("{proc}/stat"))?;
    let fields: Vec<_> = stat
        .rsplit_once(") ")
        .context("proc state")?
        .1
        .split_whitespace()
        .collect();
    ensure!(
        fields.get(1) == Some(&"1")
            && fields.get(19) == Some(&binding.start.as_str())
            && fs::read_to_string(format!("{proc}/cgroup"))?.trim()
                == format!("0::{}", binding.cgroup)
            && !Path::new("start").try_exists()?,
        "waiting init changed"
    );
    store.observe(true, &req.reserved_instance, &binding, &controller)?;
    ledger::init(&store.into_connection())?;
    // The client receives no start acknowledgement. The launcher is still at its last checkpoint.
    ledger::crash()
}

fn absent(req: &Intent, binding: &Binding) -> Result<()> {
    host::enumerate(None)?;
    ensure!(
        !Path::new(&format!("/sys/fs/cgroup/skifflet.slice/{}", req.unit)).try_exists()?
            && !Path::new(&format!("/proc/{}", binding.pid)).try_exists()?,
        "unit, cgroup or PID still present"
    );
    Ok(())
}

fn recover(mut db: Connection, req: &Intent, fault: Fault) -> Result<()> {
    let (instance, stored): (String, String) = db.query_row(
        "SELECT instance,binding FROM creation WHERE id=1",
        [],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let binding: Binding = serde_json::from_str(&stored)?;
    if instance != req.reserved_instance
        || creation(req)? != binding
        || fs::read("start")? != fs::read("created")?
    {
        ledger::transition(&db, &ledger::state(&db)?, "quarantined")?;
        bail!("binding conflict");
    }
    absent(req, &binding)?;
    let raw = match fs::read_to_string("result") {
        Ok(body) => Some(body),
        Err(e) if e.kind() == io::ErrorKind::NotFound => None,
        Err(e) => return Err(e.into()),
    };
    let state = ledger::import(&mut db, req, &binding, raw.as_deref(), fault)?;
    ensure!(
        matches!(state.as_str(), "recorded" | "cleaning" | "done"),
        "recovery blocked: {state}"
    );
    let runtime = Path::new("runtime").join(&req.invocation);
    let present = runtime.try_exists()?;
    if state == "recorded" {
        ensure!(present, "runtime missing before cleanup");
        ledger::transition(&db, "recorded", "cleaning")?;
    }
    if state != "done" {
        if fault == Fault::BeforeDelete {
            ledger::crash();
        }
        if present {
            absent(req, &binding)?;
            let status = Command::new(host::LAUNCHER)
                .arg("cleanup")
                .env_clear()
                .env("STAGE1_ID", &req.invocation)
                .env("INVOCATION_ID", &binding.manager)
                .status()?;
            ensure!(status.success(), "owned cleanup failed");
        }
        if fault == Fault::AfterDelete {
            ensure!(present, "deletion was not exercised");
            ledger::crash();
        }
        absent(req, &binding)?;
        ensure!(fs::read_dir("runtime")?.next().is_none(), "runtime residue");
        ledger::transition(&db, "cleaning", "done")?;
    }
    ensure!(
        fs::read_dir("runtime")?.next().is_none(),
        "unexpected runtime after cleanup"
    );
    let (receipt, code): (String, u8) =
        db.query_row("SELECT receipt,code FROM outcome WHERE id=1", [], |r| {
            Ok((r.get(0)?, r.get(1)?))
        })?;
    println!("{} {instance} {receipt} {code}", req.invocation);
    Ok(())
}

fn main() -> Result<()> {
    let action = env::args().nth(1).context("expected action")?;
    let cwd = env::current_dir()?;
    for path in cwd.ancestors() {
        let m = fs::symlink_metadata(path)?;
        ensure!(
            m.is_dir() && m.uid() == 0 && m.mode() & 0o022 == 0,
            "untrusted parent"
        );
    }
    let lock = File::open(".")?;
    lock.try_lock()?;
    let req: Intent = serde_json::from_slice(&fs::read("intent")?)?;
    let case = validate(&req)?;
    ensure!(
        cwd == Path::new("/var/lib/skifflet-stage1").join(&req.invocation),
        "unexpected working directory"
    );
    let path = cwd.join("state.db");
    let new = action == "submit" && !path.try_exists()?;
    if new {
        for file in ["launcher", "created", "handoff", "start", "result"] {
            ensure!(!Path::new(file).try_exists()?, "previous attempt exists");
        }
        ensure!(
            fs::read_dir("runtime")?.next().is_none(),
            "runtime already exists"
        );
    }
    let store = Store::open(&path, new, &req)?;
    if new {
        return submit(store, &req, case);
    }
    let db = store.into_connection();
    if action == "submit" {
        // The same client request key resolves to the original attempt. No second launch.
        println!("{}", req.invocation);
        return Ok(());
    }
    let fault = match action.as_str() {
        "recover" => Fault::None,
        "before-commit" => Fault::BeforeCommit,
        "after-commit" => Fault::AfterCommit,
        "before-delete" => Fault::BeforeDelete,
        "after-delete" => Fault::AfterDelete,
        _ => bail!("unsupported recovery action"),
    };
    recover(db, &req, fault)
}
