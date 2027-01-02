//! Linux developer preview. Only systemd may enter a privileged process role.
#[cfg(not(all(feature = "stage4", feature = "stage8")))]
compile_error!("both cgroup limits and startup arbitration are mandatory");
mod delegated_limits;
mod delegation;
#[path = "../../../experiments/stage9/src/engine.rs"]
mod engine;
#[path = "../../../experiments/stage9/src/host.rs"]
mod host;
mod hub;
mod lan;
#[path = "../../../experiments/stage1/src/main.rs"]
mod launcher;
mod ledger;
mod managed;
mod manager;
mod mounts;
mod network;
mod notifications;
mod oci;
mod profile;
mod registry_auth;
#[cfg(not(feature = "network"))]
compile_error!("the preview requires network ownership hooks");
mod job_pty;
mod storage;
mod store;
mod tenant;
mod terminal;
mod volume;

use anyhow::{ensure, Context, Result};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use skifflet_client::{self as api, Operation};
use std::{
    env, fs,
    os::unix::{
        fs::MetadataExt,
        net::{UnixListener, UnixStream},
    },
    path::{Path, PathBuf},
    thread,
    time::{Duration, Instant},
};

const POLICY_CAPABILITY: &str = "policy";
const BIN: &str = "/opt/skifflet-v0380/skifflet-engine";
const BASE: &str = "/var/lib/skifflet-v0380";
const CONTROLLER: &str = "/system.slice/skifflet-v0380.service";
const TEMPLATE: &str = include_str!("../../../experiments/stage1/config.template.json");

// Only the explicitly instrumented guest build checks root-owned, one-shot
// barriers. A Compose request cannot select a barrier or enable the feature.
#[inline]
fn checkpoint(_step: &str) -> Result<()> {
    #[cfg(feature = "trial-barriers")]
    if lan::offline() {
        let path = Path::new(BASE).join(format!("pause-change-{_step}"));
        if path.try_exists()? {
            let m = path.symlink_metadata()?;
            ensure!(
                m.is_file()
                    && m.uid() == 0
                    && m.nlink() == 1
                    && m.len() == 0
                    && m.mode() & 0o077 == 0
            );
            fs::remove_file(path)?;
            // SAFETY: stop only the calling test controller.
            ensure!(unsafe { libc::raise(libc::SIGSTOP) } == 0);
        }
    }
    Ok(())
}

fn token(s: &str) -> bool {
    s.len() == 32 && s.bytes().all(|b| b.is_ascii_hexdigit())
}
fn digest(bytes: impl AsRef<[u8]>) -> String {
    format!("{:x}", Sha256::digest(bytes))
}
fn boot() -> Result<String> {
    Ok(fs::read_to_string("/proc/sys/kernel/random/boot_id")?
        .trim()
        .into())
}
fn private(path: &Path) -> Result<()> {
    let stat = path.symlink_metadata()?;
    ensure!(
        stat.is_dir() && stat.uid() == 0 && stat.mode() & 0o077 == 0,
        "private directory required"
    );
    Ok(())
}

fn session() -> Result<api::Session> {
    let identity = Path::new(BASE).join("identity");
    if !identity.try_exists()? {
        ensure!(
            !Path::new(BASE).join("ledger.db").try_exists()?,
            "missing engine identity"
        );
        let id = fs::read_to_string("/proc/sys/kernel/random/uuid")?
            .trim()
            .replace('-', "");
        host::publish(Path::new(BASE), "identity", &id)?;
    } else {
        ensure!(
            Path::new(BASE).join("ledger.db").is_file(),
            "missing engine ledger"
        );
    }
    let engine = fs::read_to_string(identity)?;
    ensure!(token(&engine));
    let mut session = api::Session {
        version: api::VERSION,
        engine,
        boot: boot()?,
        scope: "root:reviewed-images".into(),
        capabilities: [
            "oci-digest",
            "compose",
            "info",
            "images",
            "volumes",
            "storagejobs",
            "labnetwork",
            "volumecreate",
            "volumeinspect",
            "volumeremove",
            "imageinspect",
            "history",
            "rmi",
            "pull",
            "pullstatus",
            "ps",
            "run",
            "terminal",
            "inspect",
            "wait",
            "logs",
            "stop",
            "rm",
        ]
        .map(String::from)
        .to_vec(),
        max_request: api::MAX_REQUEST,
        max_reply: api::MAX_REPLY,
    };
    if let Some(p) = hub::policy() {
        session.scope = "root:public-hub".into();
        session.capabilities.retain(|c| {
            !matches!(
                c.as_str(),
                "compose" | "storagejobs" | "labnetwork" | "volumecreate" | "volumeremove"
            ) && (p.allow_terminal || c != "terminal")
        });
        session.capabilities.push("public-hub".into());
        session.capabilities.push("launch-options".into());
        if p.job_resources() && (lan::offline() || importing()) {
            session.capabilities.push("volumeremove".into());
            if env::var_os("SKIFFLET_JOB_IMAGE").is_some() {
                session.capabilities.push(POLICY_CAPABILITY.into());
            }
        }
        if p.allow_private_network && lan::offline() {
            session.capabilities.push("private-network".into());
            if p.allow_compose_mounts {
                session.capabilities.push("compose-mounts".into());
            }
            if p.allow_stateful_compose {
                session
                    .capabilities
                    .extend(["stateful-compose".into(), "volumeremove".into()]);
            }
            if p.allow_oci_compose {
                session.capabilities.push(format!(
                    "compose-policy:{}",
                    hub::epoch().context("missing policy")?
                ));
                session
                    .capabilities
                    .extend(["compose".into(), "oci-compose".into()]);
                if env::var_os("SKIFFLET_JOB_IMAGE").is_none() && !importing() {
                    session.capabilities.push("catalog".into());
                }
            }
            if p.allow_loopback_publish {
                session.capabilities.push("loopback-tcp".into());
            }
        }
    }
    if hub::hosted().is_some() {
        session.scope = "root:hosted-site".into();
        session.capabilities.retain(|c| {
            matches!(
                c.as_str(),
                "info"
                    | "images"
                    | "imageinspect"
                    | "pull"
                    | "pullstatus"
                    | "compose"
                    | "catalog"
                    | "oci-compose"
                    | "private-network"
                    | "loopback-tcp"
                    | "oci-digest"
            ) || c.starts_with("compose-policy:")
        });
    }
    Ok(session)
}

fn dispatch(
    e: &engine::Engine,
    hello: &api::Session,
    pulls: &mut store::Pulls,
    op: Operation,
) -> Result<Value> {
    use Operation::*;
    if hub::hosted().is_some_and(|s| !s.allows(&op) || !hub::current()) {
        return Ok(json!({"outcome":"rejected","reason":"outside hosted site policy"}));
    }
    if env::var_os("SKIFFLET_JOB_IMAGE").is_some()
        && !(matches!(
            &op,
            Policy { .. } | Volumes {} | VolumeInspect { .. } | VolumeRemove { .. }
        ) && hub::policy().is_some_and(hub::Policy::job_resources))
        && !matches!(
            &op,
            Info {}
                | Ps {}
                | Inspect { .. }
                | Images {}
                | ImageInspect { .. }
                | History { .. }
                | Wait { .. }
                | Logs { .. }
        )
    {
        return Ok(json!({"outcome":"rejected","reason":"dedicated standalone deployment"}));
    }
    if hub::policy().is_some_and(|p| {
        matches!(&op, VolumeCreate { .. })
            || (matches!(&op, VolumeRemove { .. })
                && !((p.allow_stateful_compose || p.job_resources()) && lan::offline()))
    }) {
        return Ok(
            json!({"outcome":"rejected","reason":"operation unavailable in public image deployment"}),
        );
    }
    let args = match op {
        Policy { action } => {
            if !hello
                .capabilities
                .iter()
                .any(|cap| cap == POLICY_CAPABILITY)
            {
                return Ok(
                    json!({"outcome":"rejected","reason":"policy administration unavailable"}),
                );
            }
            let update = matches!(
                action,
                api::PolicyAction::Apply { .. } | api::PolicyAction::Revoke {}
            );
            let result = e.administer_policy(action);
            if update && automatic() && !result.as_ref().is_ok_and(|v| v["outcome"] != "ok") {
                pulls.invalidate_miss();
            }
            return result;
        }
        Catalog { project } => {
            return e.compose_catalog(hello, project.as_deref());
        }
        Compose { project, action } if hub::policy().is_some() => {
            return e.oci_compose(hello, project, action)
        }
        Compose { project, action } => return e.compose(project, action),
        Stop { .. } | Rm { .. } if !e.oci_down()? => {
            return Ok(
                json!({"outcome":"conflict","reason":"use compose down while the project owns workloads"}),
            )
        }
        Info {} => {
            return Ok(
                json!({"outcome":"ok","session":hello,"build":env!("CARGO_PKG_VERSION"),"hub_policy":hub::policy()}),
            )
        }
        Volumes {} => return volume::list(e),
        VolumeCreate { name } => return volume::create(e, &name),
        VolumeInspect { name } => return volume::inspect(e, &name),
        VolumeRemove { name, id } => return volume::remove(e, &name, &id),
        Images {} => return profile::inventory(),
        ImageInspect { image } => return store::inspect(&image, e),
        History { before, limit } => return e.history(before.as_deref(), limit),
        Rmi { image } => return pulls.remove(&image, e),
        Pull { image } => return pulls.request(&image, None),
        Pullstatus { image, pull } => return pulls.request(&image, Some(&pull)),
        Ps {} => vec!["ps".into()],
        Terminal {
            image,
            request,
            options,
        } => {
            let resolved = oci::tagged(&image);
            let Some(name) = resolved.as_deref() else {
                return Ok(json!({"outcome":"rejected","reason":"reviewed tag required"}));
            };
            if !token(&request)
                || !oci::find(name).is_some_and(|a| a.shell())
                || !terminal::owned(&request)
            {
                return Ok(json!({"outcome":"rejected","reason":"terminal not admitted"}));
            }
            let args = vec![
                "terminal".into(),
                name.into(),
                "--revision".into(),
                profile::revision(name)?,
                "--request".into(),
                request,
                "sh".into(),
            ];
            return e.handle_checked(&args, options, || {
                Ok(e.project_down()? && store::bound_tag(name)?.is_some())
            });
        }
        Run {
            image,
            request,
            command,
            options,
        } => {
            let resolved = store::resolve(&image);
            let Some(name) = resolved.as_deref() else {
                return Ok(json!({"outcome":"rejected","reason":"unreviewed image"}));
            };
            let tagged = store::is_tag(name, &image);
            let image = name.to_owned();
            if profile::resolve(
                &image,
                &command.iter().map(String::as_str).collect::<Vec<_>>(),
            )
            .is_none()
            {
                return Ok(json!({"outcome":"rejected","reason":"unreviewed image or command"}));
            }
            let revision = profile::revision(&image)?;
            let mut args = vec![
                "run".into(),
                image,
                "--revision".into(),
                revision,
                "--request".into(),
                request,
            ];
            args.extend(command);
            // A committed receipt is replayable even after the image has been retired.
            return e.handle_checked(&args, options, || {
                let command = args[6..].iter().map(String::as_str).collect::<Vec<_>>();
                Ok(e.project_down()?
                    && (!tagged || store::bound_tag(name)?.is_some())
                    && storage::available(e, &command)?)
            });
        }
        Inspect { invocation } => vec!["inspect".into(), invocation],
        Wait { invocation } => vec!["wait".into(), invocation],
        Logs { invocation } => vec!["logs".into(), invocation],
        Stop {
            invocation,
            request,
        } => vec!["stop".into(), invocation, "--request".into(), request],
        Rm {
            invocation,
            request,
        } => vec!["rm".into(), invocation, "--request".into(), request],
    };
    e.handle(&args)
}

fn negotiate(sock: &mut UnixStream, session: &api::Session) -> Result<Option<Operation>> {
    let deadline = Instant::now() + Duration::from_millis(450);
    let hello: api::Hello = api::receive(sock, api::MAX_REQUEST, deadline)?;
    if !hello.versions.contains(&api::VERSION) {
        return Ok(None);
    }
    api::send(sock, session, api::MAX_REPLY)?;
    let request: api::Request = api::receive(sock, api::MAX_REQUEST, deadline)?;
    ensure!(request.version == session.version, "version changed");
    Ok(Some(request.operation))
}

fn exchange(
    sock: &mut UnixStream,
    session: &api::Session,
    e: &engine::Engine,
    pulls: &mut store::Pulls,
) -> Result<()> {
    api::authenticate(sock)?;
    let op = match negotiate(sock, session) {
        Ok(Some(op)) => op,
        Ok(None) => {
            return api::send(
                sock,
                &json!({"outcome":"unsupported","versions":[api::VERSION]}),
                api::MAX_REPLY,
            )
        }
        Err(_) => {
            return api::send(
                sock,
                &json!({"version":api::VERSION,"outcome":"rejected","reason":"invalid exchange"}),
                api::MAX_REPLY,
            )
        }
    };
    // Once admission may have committed, a lost reply can never imply rejection.
    if delegation::policy().is_some() && !matches!(op, Operation::Info {}) {
        return api::send(
            sock,
            &json!({"outcome":"denied","version":api::VERSION}),
            api::MAX_REPLY,
        );
    }
    let mut reply = dispatch(e, session, pulls, op).unwrap_or_else(|e| {
        eprintln!("operation unavailable: {e:#}");
        json!({"outcome":"unavailable","reason":"storage or observation unavailable"})
    });
    reply["version"] = json!(session.version);
    api::send(sock, &reply, api::MAX_REPLY)
}

fn lock_controller() -> Result<fs::File> {
    use std::os::unix::fs::OpenOptionsExt;
    private(Path::new(BASE))?;
    let lock = fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW)
        .open(Path::new(BASE).join("controller.lock"))?;
    lock.try_lock()?;
    Ok(lock)
}
pub(crate) fn automatic() -> bool {
    env::var_os("SKIFFLET_AUTO_PULL").as_deref() == Some(std::ffi::OsStr::new("1"))
}

pub(crate) fn importing() -> bool {
    env::var_os("SKIFFLET_IMPORT_ONLY").as_deref() == Some(std::ffi::OsStr::new("1"))
}

fn serve() -> Result<()> {
    private(Path::new(BASE))?;
    private(Path::new(api::SOCKET).parent().unwrap())?;
    let _lock = lock_controller()?;
    let bearer = registry_auth::enabled()?;
    let scope = Path::new(BASE).join("cloud.scope");
    if let Some(delegation) = delegation::policy() {
        delegation.verify_account()?;
        ensure!(
            env::var_os("SKIFFLET_CLOUD_LAB").as_deref() == Some(std::ffi::OsStr::new("1"))
                && [
                    "SKIFFLET_JOB_IMAGE",
                    "SKIFFLET_CONTROL_REVISION",
                    "SKIFFLET_INVENTORY_PROJECT"
                ]
                .iter()
                .all(|key| env::var_os(key).is_none())
                && !automatic()
                && !importing()
                && lan::offline()
        );
        let epoch = hub::epoch().context("epoch")?;
        let binding = if bearer {
            digest(format!("bearer:{epoch}"))
        } else {
            epoch.to_owned()
        };
        if !scope.try_exists()? {
            ensure!(
                fs::read_dir(BASE)?.all(|e| e.is_ok_and(|e| e.file_name() == "controller.lock"))
            );
            host::publish(Path::new(BASE), "cloud.scope", &binding)?;
        }
        ensure!(fs::read_to_string(scope)? == binding);
    } else {
        ensure!(!scope.try_exists()? && env::var_os("SKIFFLET_CLOUD_LAB").is_none());
    }
    let binding = hub::boot_binding()?;
    let fresh = ledger::preflight(Path::new(BASE))?;
    let mut pulls = store::Pulls::new()?;
    let session = session()?;
    let engine = engine::Engine::open()?;
    volume::init(&engine)?;
    engine.init_projects()?;
    if hub::managed() {
        engine.db.execute_batch(managed::SCHEMA)?;
    }
    let prior = ledger::observe(&engine.db, fresh, &session.boot)?;
    if hub::managed() {
        engine.managed_boot(prior.as_deref(), binding.as_deref().context("binding")?)?;
    } else if let (Some(binding), Some(prior)) = (binding, prior) {
        if let Err(error) = engine.resume_hosted(&prior, &binding) {
            eprintln!("hosted boot held for review: {error:#}");
        }
    }
    if Path::new(api::SOCKET).try_exists()? {
        fs::remove_file(api::SOCKET)?;
    }
    let delegated = delegation::bind()?;
    let reader = engine.inventory_listener()?;
    let jobs = engine.jobs_listener()?;
    ensure!(jobs.is_some() || !hub::policy().is_some_and(hub::Policy::job_resources));
    ensure!(reader.is_none() || jobs.is_none());
    let control = engine.control_listener(reader.as_ref().map(|(_, project)| project.as_str()))?;
    let logs = reader.as_ref().map(|_| engine.log_listener()).transpose()?;
    let socket = UnixListener::bind(api::SOCKET)?;
    socket.set_nonblocking(true)?;
    let mut notices = notifications::Subscription::default();
    loop {
        if hub::managed() && Path::new("/run/skifflet-v0380/freeze").try_exists()? {
            engine.freeze_managed()?;
            fs::write("/run/skifflet-v0380/frozen", &session.boot)?;
            loop {
                thread::sleep(Duration::from_secs(1));
            }
        }
        if hub::managed() {
            engine.expire_recovery()?;
        }
        pulls.tick();
        let changes = engine.db.total_changes();
        let tick = engine.tick();
        let quiet = tick.is_ok() && changes == engine.db.total_changes() && !pulls.busy();
        if let Err(err) = tick {
            eprintln!("reconciliation: {err:#}");
        }
        if let Some(jobs) = &jobs {
            jobs.tick(&engine, &mut pulls);
        }
        if let Some(control) = &control {
            control.tick(&engine);
        }
        if let Some((listener, project)) = &reader {
            if let Some(logs) = &logs {
                if let Err(err) = engine.serve_logs(logs, project) {
                    eprintln!("logs unavailable: {err:#}");
                }
            }
            if let Err(err) = engine.serve_inventory(listener, project) {
                eprintln!("inventory unavailable: {err:#}");
            }
        }
        if let Some(l) = &delegated {
            if let Ok((mut peer, _)) = l.accept() {
                if let Err(err) = delegation::exchange(&mut peer, &session, &engine, &mut pulls) {
                    eprintln!("delegated exchange: {err:#}");
                }
            }
        }
        match socket.accept() {
            Ok((mut sock, _)) => {
                let _ = exchange(&mut sock, &session, &engine, &mut pulls);
            }
            Err(err) if err.kind() == std::io::ErrorKind::WouldBlock => {
                engine.wait_for_work(
                    &socket,
                    &mut notices,
                    quiet
                        && delegated.is_none()
                        && reader.is_none()
                        && jobs.is_none()
                        && control.is_none(),
                );
            }
            Err(err) => return Err(err.into()),
        }
    }
}

fn main() -> Result<()> {
    ensure!(unsafe { libc::geteuid() } == 0);
    unsafe {
        libc::umask(0o077);
    }
    hub::load()?;
    oci::load()?;
    let mut args = env::args().skip(1);
    let role = args.next().unwrap_or_default();
    ensure!(args.next().is_none());
    let cg = fs::read_to_string("/proc/self/cgroup")?;
    if role == "migrate" {
        let _lock = lock_controller()?;
        return ledger::migrate(Path::new(BASE), &profile::deployment()?);
    }
    if role == "controller" {
        hub::check_controller(hub::hosted().is_some(), |key| env::var_os(key))?;
        if hub::hosted().is_some() {
            ensure!(
                cfg!(feature = "pilot-private-netns") && !cfg!(feature = "trial-barriers"),
                "hosted site requires the private network build without trial hooks"
            );
        }
        ensure!(
            !hub::dynamic() || automatic(),
            "tag updates require automatic pull"
        );
        if env::var_os("SKIFFLET_AUTO_PULL").is_some() {
            ensure!(
                automatic()
                    && !importing()
                    && lan::offline()
                    && env::var("SKIFFLET_JOB_IMAGE").as_deref() == Ok("*")
                    && hub::policy().is_some_and(|p| p.job_resources()
                        && !p.allow_job_restart
                        && !p.allow_private_network
                        && !p.allow_terminal)
            );
        }
        if importing() {
            ensure!(cg.trim() == "0::/system.slice/skifflet-v0380-import.service");
            ensure!(
                env::var_os("SKIFFLET_OFFLINE").is_none()
                    && env::var("SKIFFLET_JOB_IMAGE").as_deref() == Ok("*")
                    && hub::policy().is_some_and(hub::Policy::job_resources)
            );
        } else {
            ensure!(env::var_os("SKIFFLET_IMPORT_ONLY").is_none());
            ensure!(cg.trim() == format!("0::{CONTROLLER}"));
        }
        return serve();
    }
    let id = env::var("STAGE1_ID")?;
    ensure!(token(&id));
    let dir = Path::new(BASE).join(&id);
    private(&dir)?;
    ensure!(env::current_dir()? == dir);
    let spec: engine::Intent = serde_json::from_slice(&fs::read("intent")?)?;
    ensure!(
        spec.id == id
            && spec.profile == env::var("STAGE1_CASE")?
            && spec.fixture == env::var("STAGE1_FIXTURE")?
    );
    profile::image(&spec.profile)?;
    ensure!(spec.process.is_some() == oci::find(&spec.profile).is_some());
    ensure!(role == "cleanup" || spec.boot == boot()?);
    if role == "tenant" {
        ensure!(cg.trim() == format!("0::{CONTROLLER}"));
        launcher::protect::reexec()?;
        return tenant::run(&spec);
    }
    let unit = format!("/skifflet.slice/{}", spec.unit());
    let expected = match role.as_str() {
        "" => format!("{unit}/launcher"),
        "stop" | "post" => format!("{unit}/.control"),
        "expire" => format!("/system.slice/s8d{id}.service"),
        "cleanup" | "cancel" => CONTROLLER.into(),
        _ => anyhow::bail!("invalid role"),
    };
    ensure!(cg.trim() == format!("0::{expected}"));
    let socket = spec.terminal.as_deref().map(api::console_path);
    launcher::run_profile_console(
        BASE,
        profile::check_bundle,
        spec.executable(),
        spec.capture,
        socket,
        spec.handoff(),
        spec.options.controls(),
    )
    .map_err(|e| anyhow::anyhow!("{e}"))
}

#[cfg(test)]
mod policy_tests {
    use super::*;
    #[test]
    fn advertised_name_matches_the_wire_operation() {
        let op = Operation::Policy {
            action: api::PolicyAction::Show {},
        };
        assert_eq!(serde_json::to_value(op).unwrap()["op"], POLICY_CAPABILITY);
    }
}
