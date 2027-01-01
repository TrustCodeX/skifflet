//! A standalone ID owns its invocation history and retained volume references.
use super::*;
use crate::{job_pty, lan, volume};
use api::jobs::{Resources, Restart};
#[path = "execution.rs"]
mod execution;
#[path = "image_actions.rs"]
mod image_actions;
#[path = "recovery.rs"]
mod recovery;
use api::jobs::{Action, Request, MAX, SOCKET, UID};
use recovery::Lifecycle;
use std::sync::mpsc::{sync_channel, Receiver};
use std::{cell::RefCell, collections::HashMap};

const DRAIN: &str = "/run/skifflet-v0380/drain";
const ENABLE: &str = "/run/skifflet-v0380/execution-enabled";
const SQL: &str = "
CREATE TABLE IF NOT EXISTS standalone(
 id TEXT PRIMARY KEY,name TEXT NOT NULL,image TEXT NOT NULL,revision TEXT NOT NULL,argv TEXT NOT NULL,created INTEGER NOT NULL,terminal TEXT NOT NULL,
 resources TEXT NOT NULL, manual INTEGER NOT NULL DEFAULT 0,drained INTEGER NOT NULL DEFAULT 0,blocked INTEGER NOT NULL DEFAULT 0,
 restarts INTEGER NOT NULL DEFAULT 0,spent INTEGER NOT NULL DEFAULT 0, invocation TEXT UNIQUE REFERENCES attempts(id),retired INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS standalone_history(
 container TEXT NOT NULL REFERENCES standalone(id),generation INTEGER NOT NULL,
 invocation TEXT UNIQUE NOT NULL REFERENCES attempts(id),PRIMARY KEY(container,generation));
CREATE TABLE IF NOT EXISTS standalone_attachments(
 container TEXT NOT NULL REFERENCES standalone(id),name TEXT NOT NULL,volume_id TEXT NOT NULL,
 released INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(container,name));
CREATE UNIQUE INDEX IF NOT EXISTS standalone_holder ON standalone_attachments(volume_id) WHERE released=0;
CREATE UNIQUE INDEX IF NOT EXISTS standalone_name ON standalone(name) WHERE retired=0;";

pub(crate) struct Jobs {
    scope: Scope,
    next_check: std::cell::Cell<Instant>,
    retries: RefCell<HashMap<String, Instant>>,
    sessions: RefCell<HashMap<String, job_pty::Session>>,
    tickets: RefCell<HashMap<String, Ticket>>,
    inbox: Receiver<(Instant, UnixStream, Request)>,
}
struct Ticket {
    container: String,
    invocation: String,
    expires: Instant,
    // None before start, -1 during the single attempt, then its exit code.
    result: Option<job_pty::Exit>,
}
struct Job {
    id: String,
    name: String,
    image: String,
    revision: String,
    argv: Vec<String>,
    terminal: Option<[u16; 2]>,
    resources: Resources,
    life: Lifecycle,
    created: u64,
    invocation: Option<String>,
}

// A wildcard enables the public profile, never a repository policy override.
enum Scope {
    Fixed(String),
    Public,
}
impl Scope {
    fn source(&self, policy: &hub::Policy, input: &str) -> Option<String> {
        if input.starts_with("localhost/") {
            return None;
        }
        let source = policy.canonical(input).ok()?;
        match self {
            Self::Fixed(pin) if pin != &source => None,
            _ => Some(source),
        }
    }
    fn permits(&self, policy: &hub::Policy, argv: &[String]) -> bool {
        match self {
            Self::Fixed(_) => allowed(argv),
            Self::Public => {
                !argv.is_empty()
                    && policy.permits(&argv.iter().map(String::as_str).collect::<Vec<_>>())
            }
        }
    }
    fn allows(&self, grant: &Grant, job: &Job) -> bool {
        match grant {
            Grant::Installed(policy) => matches!(self, Scope::Public) && policy.allows(job),
            Grant::Temporary(marker) => self.approved(marker, job),
        }
    }
    fn approved(&self, marker: &str, job: &Job) -> bool {
        match self {
            Self::Fixed(pin) => {
                marker.is_empty()
                    && pin == &job.image
                    && pin.ends_with(&format!("@{}", job.revision))
            }
            Self::Public => marker
                .lines()
                .any(|s| s.split_once(' ') == Some((job.image.as_str(), job.revision.as_str()))),
        }
    }
}
fn allowed(argv: &[String]) -> bool {
    matches!(
        argv.iter()
            .map(String::as_str)
            .collect::<Vec<_>>()
            .as_slice(),
        ["echo", "skifflet"] | ["id", "-u"] | ["true"] | ["false"] | ["sleep", "8"]
    )
}
fn valid(name: &str) -> bool {
    (2..=63).contains(&name.len())
        && name.as_bytes()[0].is_ascii_lowercase()
        && name
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"-_".contains(&b))
}
enum Grant {
    Temporary(String),
    Installed(execution::Policy),
}

impl Engine {
    pub(crate) fn current_approval(source: &str, policy: &str, grant: &store::Approval) -> bool {
        automatic()
            && hub::current()
            && hub::policy().is_some_and(|host| {
                execution::read(host).is_ok_and(|p| {
                    p.fingerprint == policy && p.approval(source).as_ref() == Some(grant)
                })
            })
    }

    /// Check both the host and the live operator document on request, poll and publication.
    pub(crate) fn permitted_import(source: &str) -> bool {
        importing()
            && hub::current()
            && hub::policy().is_some_and(|host| {
                execution::read(host).is_ok_and(|grant| grant.permits_pull(host, source))
            })
    }
}

fn activation(policy: &hub::Policy) -> Result<Option<Grant>> {
    if policy.job_resources() {
        if importing() {
            return Ok(None);
        }
        // A broken grant closes admission, not observation, stop or cleanup.
        return Ok(execution::read(policy).ok().map(Grant::Installed));
    }
    match fs::symlink_metadata(ENABLE) {
        Ok(m) => {
            ensure!(
                m.is_file()
                    && m.uid() == 0
                    && m.mode() & 0o7777 == 0o400
                    && m.nlink() == 1
                    && m.len() <= 4096
            );
            Ok(Some(Grant::Temporary(fs::read_to_string(ENABLE)?)))
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e.into()),
    }
}
fn exit_code(result: &Value) -> Result<i64> {
    match result["kind"].as_str() {
        Some("exited") => result["code"].as_i64().context("missing status"),
        Some("killed" | "dumped") => {
            let status = result["status"].as_str().context("missing signal")?;
            let number = match status {
                "KILL" => libc::SIGKILL,
                "HUP" => libc::SIGHUP,
                "INT" => libc::SIGINT,
                "TERM" => libc::SIGTERM,
                "XFSZ" => libc::SIGXFSZ,
                "SEGV" => libc::SIGSEGV,
                "ABRT" => libc::SIGABRT,
                "SYS" => libc::SIGSYS,
                _ => status.parse::<i32>()?,
            };
            ensure!((1..=64).contains(&number));
            Ok(128 + i64::from(number))
        }
        _ => anyhow::bail!("unconfirmed termination"),
    }
}
fn options(policy: &hub::Policy, job: &Job) -> Result<api::Launch> {
    resource_options(policy, &job.resources, job.terminal.is_some(), &job.id)
}

fn resource_options(
    policy: &hub::Policy,
    r: &Resources,
    terminal: bool,
    id: &str,
) -> Result<api::Launch> {
    let mut options = api::Launch {
        env: r.env.clone(),
        cpu_millis: r.limits.cpu_millis,
        memory_mib: r.limits.memory_mib,
        pids: r.limits.pids,
        ..Default::default()
    };
    ensure!(r.distinct() && r.limits.within(Default::default()));
    ensure!(!r.init || (policy.allow_job_init && !terminal));
    if r.restart != Restart::No {
        ensure!(
            policy.allow_job_restart
                && policy.allow_services
                && r.detached
                && matches!(
                    r.restart,
                    Restart::OnFailure(1..=2) | Restart::UnlessStopped
                )
        );
    }
    if !r.env.is_empty() || !r.volumes.is_empty() || !r.ports.is_empty() {
        ensure!(policy.job_resources() && !terminal);
        ensure!(r
            .volumes
            .iter()
            .all(|m| policy.job_target(&m.name) == Some(m.target.as_str())));
        if !r.ports.is_empty() {
            ensure!(r.ports.iter().all(|port| policy.job_port(port)));
            options.network = Some("private".into());
            options.name = Some(format!("job-{}", &id[..12]));
        }
    }
    ensure!(!r.detached || !terminal);
    ensure!(policy.grants(&options));
    Ok(options)
}

// A label alone never authorizes adoption of an existing directory. Only
// the first create may provision. Later requests must match its receipt.
fn job_volume(e: &Engine, name: &str, expected: Option<&str>) -> Result<volume::Volume> {
    let v = if let Some(existing) = volume::lookup(e, name)? {
        ensure!(e.db.query_row(
            "SELECT EXISTS(SELECT 1 FROM standalone_attachments WHERE volume_id=?)",
            [&existing.id],
            |r| r.get::<_, bool>(0)
        )?);
        existing
    } else {
        ensure!(expected.is_none());
        ensure!(volume::create(e, name)?["outcome"] == "ok");
        volume::lookup(e, name)?.context("missing new volume")?
    };
    ensure!(v.uid == volume::OWNER && expected.is_none_or(|id| id == v.id));
    v.verify()?;
    Ok(v)
}

fn intent(job: &Job) -> Result<Intent> {
    let binding = hub::for_job(&job.image, &job.revision).context("missing image")?;
    let key = binding.key.as_str();
    ensure!(
        profile::revision(key)? == job.revision,
        "image revision changed"
    );
    let mut i = Intent::new(&format!("job-{}", &job.id[..24]), key, None)?;
    i.terminal_job = hub::policy().is_some_and(|p| p.allow_terminal);
    i.capture = job.terminal.is_none();
    if let Some(size) = job.terminal {
        ensure!(i.terminal_job && job.argv == ["sh"] && job_pty::valid(size));
        i.terminal = Some(job.id[..32].into());
    }
    i.options = options(hub::policy().context("policy")?, job)?;
    i.job_init = job.resources.init;
    i.service = job.resources.detached && hub::policy().is_some_and(|p| p.allow_services);
    if let Some(label) = &i.options.name {
        i.job_links = Some(api::Links {
            networks: [(0, vec![label.clone()])].into(),
            ports: job
                .resources
                .ports
                .iter()
                .map(|p| (p.host, p.target))
                .collect(),
        });
    }
    if i.job_init {
        ensure!(
            matches!(store::location(key)?.join("rootfs/skifflet-init").symlink_metadata(),Err(e) if e.kind()==std::io::ErrorKind::NotFound),
            "occupied init path"
        );
    }
    for m in &job.resources.volumes {
        let target = store::location(key)?
            .join("rootfs")
            .join(m.target.trim_start_matches('/'));
        ensure!(
            matches!(target.symlink_metadata(),Err(e) if e.kind()==std::io::ErrorKind::NotFound),
            "occupied mount target"
        );
    }
    i.process = Some(store::process(
        key,
        &job.argv,
        i.terminal.is_some(),
        &i.options,
    )?);
    i.config_digest = digest(i.config());
    Ok(i)
}

impl Engine {
    pub(crate) fn jobs_listener(&self) -> Result<Option<Jobs>> {
        let Some(image) = env::var_os("SKIFFLET_JOB_IMAGE") else {
            return Ok(None);
        };
        let policy = hub::policy().context("job policy")?;
        let scope = match image.to_str().context("image")? {
            "*" => Scope::Public,
            raw => {
                let pin = policy.canonical(raw)?;
                ensure!(pin.contains("@sha256:"));
                Scope::Fixed(pin)
            }
        };
        ensure!(
            hub::current()
                && policy.allow_commands
                && (policy.job_resources() || !policy.allow_private_network)
                && (!policy.job_resources()
                    || (matches!(scope, Scope::Public) && (lan::offline() || importing())))
                && (!policy.allow_terminal
                    || (matches!(scope, Scope::Public)
                        && env::var("SKIFFLET_OFFLINE").as_deref() == Ok("1")))
                && !policy.allow_oci_compose
        );
        self.db.execute_batch(SQL)?;
        if importing() {
            ensure!(
                policy.job_resources()
                    && !policy.allow_job_restart
                    && !policy.allow_private_network
            );
            ensure!(
                self.jobs(&scope, policy)?.is_empty() && self.active()?.is_empty(),
                "import requires an empty profile"
            );
            ensure!(
                !Path::new("/etc/skifflet-v0380/execution.json").try_exists()?,
                "revoke execution first"
            );
        }
        let listener = Self::bind_projection(Path::new(SOCKET), UID)?;
        listener.set_nonblocking(false)?;
        let (tx, inbox) = sync_channel(8);
        thread::Builder::new()
            .name("standalone".into())
            .spawn(move || {
                for conn in listener.incoming() {
                    let Ok(mut s) = conn else { continue };
                    if api::require_uid(&s, UID).is_err() {
                        continue;
                    }
                    let now = Instant::now();
                    if let Ok(req) = api::receive(&mut s, MAX, now + Duration::from_millis(500)) {
                        let _ = tx.try_send((now, s, req));
                    }
                }
            })?;
        Ok(Some(Jobs {
            scope,
            next_check: std::cell::Cell::new(Instant::now()),
            retries: Default::default(),
            inbox,
            sessions: Default::default(),
            tickets: Default::default(),
        }))
    }
    fn jobs(&self, scope: &Scope, policy: &hub::Policy) -> Result<Vec<Job>> {
        let mut stmt=self.db.prepare("SELECT id,name,image,argv,invocation,created,revision,terminal,resources,manual,drained,blocked,restarts,spent FROM standalone WHERE retired=0 ORDER BY rowid LIMIT 3")?;
        let mut rows = stmt.query([])?;
        let mut jobs = vec![];
        while let Some(row) = rows.next()? {
            let j = Job {
                id: row.get(0)?,
                name: row.get(1)?,
                image: row.get(2)?,
                argv: serde_json::from_str(&row.get::<_, String>(3)?)?,
                invocation: row.get(4)?,
                created: row.get(5)?,
                revision: row.get(6)?,
                terminal: serde_json::from_str(&row.get::<_, String>(7)?)?,
                resources: serde_json::from_str(&row.get::<_, String>(8)?)?,
                life: Lifecycle {
                    manual: row.get(9)?,
                    drained: row.get(10)?,
                    blocked: row.get(11)?,
                    restarts: row.get(12)?,
                    spent: row.get(13)?,
                },
            };
            ensure!(
                scope.source(policy, &j.image).as_ref() == Some(&j.image)
                    && j.id.len() == 64
                    && j.id.bytes().all(|b| b.is_ascii_hexdigit())
                    && valid(&j.name)
                    && scope.permits(policy, &j.argv)
            );
            jobs.push(j);
        }
        ensure!(jobs.len() <= 2);
        Ok(jobs)
    }

    fn job_view(&self, j: &Job, output: bool) -> Result<Value> {
        let mut view = json!({"status":200,"id":j.id,"name":j.name,"image":j.image,"tty":j.terminal.is_some(),"revision":j.revision,"argv":j.argv,"state":"created","created":j.created,"resources":j.resources});
        if let Some(id) = &j.invocation {
            let (i, p) = self.load(id)?.context("missing attempt")?;
            ensure!(i.workload == format!("job-{}", &j.id[..24]) && j.revision == i.revision);
            ensure!(!matches!(
                p.phase.as_str(),
                "unknown" | "quarantine" | "interrupted"
            ));
            view["restarts"] = json!(j.life.restarts);
            view["blocked"] = json!(j.life.blocked);
            if j.pending(self, &i, &p)? {
                view["state"] = json!("restarting");
                view["clean"] = json!(false);
                return Ok(view);
            }
            view["state"] = json!(if p.phase == "exited" {
                "exited"
            } else if p.phase == "running" {
                "running"
            } else {
                "starting"
            });
            view["clean"] = json!(p.clean);
            if let Some(result) = &p.result {
                ensure!(result["source"] == "main" && (i.capture || i.terminal.is_some()));
                view["code"] = json!(exit_code(result)?);
                if output && p.clean && i.capture {
                    for stream in ["stdout", "stderr"] {
                        let path = i.dir().join(stream);
                        let file = path.symlink_metadata()?;
                        ensure!(
                            file.is_file()
                                && file.uid() == 0
                                && file.nlink() == 1
                                && file.mode() & 0o777 == 0o600
                                && file.len() <= api::jobs::STREAM as u64
                        );
                        view[stream] = json!(fs::read(path)?);
                    }
                }
            }
        }
        Ok(view)
    }
}

impl Jobs {
    fn launch(&self, e: &Engine, j: &Job, changed_boot: bool) -> Result<Value> {
        ensure!(!Path::new(DRAIN).try_exists()?);
        ensure!(fs2_available()? > 1 << 30);
        let mut i = intent(j)?;
        if !j.resources.volumes.is_empty() {
            let mut entries = vec![];
            for m in &j.resources.volumes {
                let id:String=e.db.query_row("SELECT volume_id FROM standalone_attachments WHERE container=? AND name=? AND released=0",params![j.id,m.name],|r|r.get(0))?;
                entries.push((m.clone(), job_volume(e, &m.name, Some(&id))?));
            }
            i.mounts = Some(crate::mounts::Mounts::standalone(entries)?);
        }
        let Ok(lease) = e.network.reserve(&mut i) else {
            return Ok(json!({"status":409}));
        };
        i.config_digest = digest(i.config());
        let tx = e.db.unchecked_transaction()?;
        let progress = Progress {
            phase: "requested".into(),
            remove: true,
            ..Default::default()
        };
        tx.execute(
            "INSERT INTO attempts(id,name,intent,progress) VALUES(?,?,?,?)",
            params![
                i.id,
                i.workload,
                serde_json::to_string(&i)?,
                serde_json::to_string(&progress)?
            ],
        )?;
        let generation = j.life.restarts + u32::from(j.invocation.is_some());
        let spent = if changed_boot || j.invocation.is_none() {
            0
        } else {
            j.life.spent + 1
        };
        ensure!(tx.execute("UPDATE standalone SET invocation=?,restarts=?,spent=?,drained=0 WHERE id=? AND invocation IS ? AND manual=0 AND blocked=0 AND retired=0",params![i.id,generation,spent,j.id,j.invocation])?==1);
        tx.execute(
            "INSERT INTO standalone_history(container,generation,invocation) VALUES(?,?,?)",
            params![j.id, generation, i.id],
        )?;
        tx.commit()?;
        e.network.commit(lease);
        Ok(json!({"status":202,"id":j.id}))
    }

    pub(crate) fn tick(&self, e: &Engine, pulls: &mut store::Pulls) {
        if let Err(err) = self.reconcile_services(e) {
            eprintln!("service reconciliation failed: {err:#}");
        }
        let Ok((at, mut s, req)) = self.inbox.try_recv() else {
            return;
        };
        if at.elapsed() > Duration::from_secs(4) {
            return;
        }
        let reply = self.apply(e, pulls, req, &s).unwrap_or_else(|err| {
            eprintln!("standalone request failed: {err:#}");
            json!({"status":503})
        });
        if !reply.is_null() && s.set_nonblocking(true).is_ok() {
            let _ = api::send(&mut s, &reply, api::jobs::REPLY);
        }
    }

    fn apply(
        &self,
        e: &Engine,
        pulls: &mut store::Pulls,
        req: Request,
        socket: &UnixStream,
    ) -> Result<Value> {
        ensure!(hub::current());
        let policy = hub::policy().context("missing policy")?;
        let jobs = e.jobs(&self.scope, policy)?;
        if importing() && !matches!(req, Request::List | Request::Pull { .. }) {
            return Ok(json!({"status":403}));
        }
        let activation = activation(policy)?;
        if activation.is_some()
            && pulls.busy()
            && !(automatic() && matches!(&req, Request::Pull { .. }))
        {
            return Ok(json!({"status":409}));
        }
        let denied = json!({"status":403});
        let conflict = json!({"status":409});
        if Path::new(DRAIN).try_exists()?
            && matches!(
                req,
                Request::Create { .. }
                    | Request::Member {
                        action: Action::Start,
                        ..
                    }
            )
        {
            return Ok(conflict);
        }
        let mut sessions = self.sessions.borrow_mut();
        sessions.retain(|_, s| s.active());
        let mut tickets = self.tickets.borrow_mut();
        tickets
            .retain(|_, t| t.expires > Instant::now() && jobs.iter().any(|j| j.id == t.container));
        let grant = |j: &Job| {
            policy.allow_terminal
                && j.terminal.is_none()
                && activation.as_ref().is_some_and(|m| self.scope.allows(m, j))
        };
        match req {
            Request::ExecCreate { target } => {
                let Some(job) = jobs.iter().find(|j| j.id == target) else {
                    return Ok(denied);
                };
                if !grant(job) {
                    return Ok(denied);
                }
                if tickets.len() >= 32
                    || tickets.iter().any(|(k, t)| {
                        t.container == target && (t.result.is_none() || sessions.contains_key(k))
                    })
                    || e.job_view(job, false)?["state"] != "running"
                {
                    return Ok(conflict);
                }
                let id = digest(uuid()?);
                tickets.insert(
                    id.clone(),
                    Ticket {
                        container: target,
                        invocation: job.invocation.clone().context("unstarted")?,
                        expires: Instant::now() + Duration::from_secs(10),
                        result: None,
                    },
                );
                Ok(json!({"status":201,"id":id}))
            }
            Request::ExecStart { id, size } => {
                let Some(t) = tickets.get_mut(&id) else {
                    return Ok(denied);
                };
                let Some(job) = jobs.iter().find(|j| j.id == t.container) else {
                    return Ok(denied);
                };
                if !grant(job) || !job_pty::valid(size) {
                    return Ok(denied);
                }
                if t.result.is_some()
                    || job.invocation.as_ref() != Some(&t.invocation)
                    || e.job_view(job, false)?["state"] != "running"
                {
                    return Ok(conflict);
                }
                let (i, p) = e.load(&t.invocation)?.context("missing attempt")?;
                ensure!(p.phase == "running" && !p.stop && i.revision == job.revision);
                let result = std::sync::Arc::new(std::sync::atomic::AtomicI32::new(-1));
                t.expires = Instant::now() + Duration::from_secs(100);
                t.result = Some(result.clone());
                match job_pty::open(
                    socket.try_clone()?,
                    &id[..32],
                    size,
                    Some((&i, result.clone())),
                ) {
                    Ok(session) => {
                        sessions.insert(id, session);
                        Ok(Value::Null)
                    }
                    Err(error) => {
                        result.store(125, std::sync::atomic::Ordering::Release);
                        Err(error)
                    }
                }
            }
            Request::ExecInspect { id } => {
                let Some(t) = tickets.get(&id) else {
                    return Ok(denied);
                };
                let code = t
                    .result
                    .as_ref()
                    .map(|r| r.load(std::sync::atomic::Ordering::Acquire));
                Ok(
                    json!({"status":200,"ID":id,"ContainerID":t.container,"Running":code==Some(-1),"ExitCode":code.filter(|v|*v>=0)}),
                )
            }
            Request::Attach { id } => {
                let Some(j) = jobs.iter().find(|j| j.id == id) else {
                    return Ok(denied);
                };
                let Some(size) = j.terminal else {
                    return Ok(denied);
                };
                if !policy.allow_terminal
                    || !activation.as_ref().is_some_and(|m| self.scope.allows(m, j))
                {
                    return Ok(denied);
                }
                if j.invocation.is_some() || sessions.contains_key(&id) {
                    return Ok(conflict);
                }
                let session = job_pty::open(socket.try_clone()?, &id[..32], size, None)?;
                sessions.insert(id, session);
                Ok(Value::Null)
            }
            Request::Resize { id, size } => {
                if !job_pty::valid(size) {
                    return Ok(denied);
                }
                let Some(s) = sessions.get(&id) else {
                    return Ok(conflict);
                };
                s.resize(size)?;
                Ok(json!({"status":200}))
            }
            Request::Images(action) => {
                if !automatic()
                    || !hub::dynamic()
                    || (action.writes()
                        && !matches!(&activation,Some(Grant::Installed(p)) if p.manage_images))
                {
                    return Ok(denied);
                }
                if pulls.busy() {
                    return Ok(conflict);
                }
                image_actions::apply(e, &jobs, action)
            }
            Request::Pull { peer, image, poll } => {
                if hub::local_only() {
                    return Ok(denied);
                }
                let Some(source) = self.scope.source(policy, &image) else {
                    return Ok(denied);
                };
                let result = if automatic() {
                    let Some(Grant::Installed(p)) = &activation else {
                        return Ok(denied);
                    };
                    // Direct pull and --pull=always are the same Docker request.
                    if poll.is_none()
                        && matches!(p.approval(&source), Some(store::Approval::Repository))
                    {
                        if pulls.busy() {
                            return Ok(conflict);
                        }
                        pulls.remember(
                            peer,
                            source.clone(),
                            store::Approval::Repository,
                            p.fingerprint.clone(),
                        );
                    }
                    pulls.fetch_missing(peer, &source, &p.fingerprint, poll.as_deref())?
                } else {
                    if (policy.job_resources() && !Engine::permitted_import(&source))
                        || activation.is_some()
                        || !jobs.is_empty()
                    {
                        return Ok(denied);
                    }
                    pulls.request(&source, poll.as_deref())?
                };
                Ok(match result["outcome"].as_str() {
                    Some("ok") => {
                        let entry = hub::by_source(&source).context("missing publication")?;
                        ensure!(result["digest"] == profile::revision(&entry.key)?);
                        json!({"status":200,"digest":result["digest"]})
                    }
                    Some("pending") => json!({"status":202,"poll":result["pull"]}),
                    Some("conflict") => conflict,
                    Some("rejected") => denied,
                    _ => json!({"status":503}),
                })
            }
            Request::Create {
                peer,
                requested,
                image,
                name,
                argv,
                terminal,
                resources,
            } => {
                let Some(source) = self.scope.source(policy, &image) else {
                    return Ok(denied);
                };
                let Some(marker) = activation else {
                    return Ok(denied);
                };
                if !self.scope.permits(policy, &argv)
                    || terminal.is_some_and(|size| {
                        !policy.allow_terminal || argv != ["sh"] || !job_pty::valid(size)
                    })
                {
                    return Ok(denied);
                }
                let entry = hub::by_source(&source);
                let revision = match (&entry, &marker) {
                    (Some(e), _) => profile::revision(&e.key)?,
                    (None, Grant::Installed(p)) if automatic() && peer != 0 => {
                        match p.approval(&source) {
                            Some(store::Approval::Pinned(pin)) => pin,
                            // An unknown revision cannot satisfy a digest-specific rule.
                            Some(store::Approval::Repository) => String::new(),
                            None => return Ok(denied),
                        }
                    }
                    _ => return Ok(json!({"status":404})),
                };
                let id = digest(uuid()?);
                let name = name.unwrap_or_else(|| format!("job-{}", &id[..12]));
                if !valid(&name) {
                    return Ok(denied);
                }
                if jobs.len() >= 2 || jobs.iter().any(|j| j.name == name) {
                    return Ok(conflict);
                }
                let mut job = Job {
                    life: Default::default(),
                    id,
                    resources,

                    name,
                    image: source,
                    revision,
                    argv,
                    terminal,
                    invocation: None,
                    created: std::time::SystemTime::now()
                        .duration_since(std::time::UNIX_EPOCH)?
                        .as_secs(),
                };
                // Only the engine assigns effective limits. Legacy profiles
                // accept omitted limits or the exact historical values.
                if !job.resources.limits.is_host() {
                    return Ok(denied);
                }
                let limits = match &marker {
                    Grant::Installed(p) => p.resolve(&job, requested),
                    _ => requested
                        .resolve(Default::default())
                        .filter(api::jobs::Limits::is_host),
                };
                let Some(limits) = limits else {
                    return Ok(denied);
                };
                job.resources.limits = limits;
                // Verify the same root, process and limits now and again on start.
                if !self.scope.allows(&marker, &job) {
                    return Ok(denied);
                }
                if options(policy, &job).is_err() {
                    return Ok(denied);
                }
                if entry.is_none() {
                    let Grant::Installed(p) = marker else {
                        return Ok(denied);
                    };
                    if let Some(store::Approval::Pinned(pin)) = p.approval(&job.image) {
                        if pulls.busy() {
                            return Ok(conflict);
                        }
                        pulls.remember(
                            peer,
                            job.image,
                            store::Approval::Pinned(pin),
                            p.fingerprint,
                        );
                    }
                    return Ok(json!({"status":404}));
                }
                intent(&job)?;
                // Check the entire set before allocating a missing member.
                for m in &job.resources.volumes {
                    if jobs
                        .iter()
                        .any(|other| other.resources.volumes.iter().any(|a| a.name == m.name))
                    {
                        return Ok(conflict);
                    }
                    if let Some(v) = volume::lookup(e, &m.name)? {
                        job_volume(e, &m.name, Some(&v.id))?;
                    }
                }
                let volumes = job
                    .resources
                    .volumes
                    .iter()
                    .map(|m| job_volume(e, &m.name, None))
                    .collect::<Result<Vec<_>>>()?;
                let tx = e.db.unchecked_transaction()?;
                tx.execute(
                    "INSERT INTO standalone(id,name,image,revision,argv,created,terminal,resources) VALUES(?,?,?,?,?,?,?,?)",
                    params![job.id,job.name,job.image,job.revision,serde_json::to_string(&job.argv)?,job.created,serde_json::to_string(&job.terminal)?,serde_json::to_string(&job.resources)?],
                )?;
                for v in volumes {
                    tx.execute("INSERT INTO standalone_attachments(container,name,volume_id) VALUES(?,?,?)",params![job.id,v.name,v.id])?;
                }
                tx.commit()?;
                Ok(json!({"status":201,"id":job.id}))
            }
            Request::List => {
                let rows = jobs
                    .iter()
                    .map(|j| e.job_view(j, false))
                    .collect::<Result<Vec<_>>>()?;
                Ok(json!({"status":200,"rows":rows}))
            }
            Request::Member { action, target } => {
                if target.is_empty() {
                    return Ok(denied);
                }
                let mut ids = jobs.iter().filter(|j| j.id.starts_with(&target));
                let j = if let Some(j) = jobs.iter().find(|j| j.name == target) {
                    j
                } else if let Some(j) = ids.next() {
                    if ids.next().is_some() {
                        return Ok(conflict);
                    }
                    j
                } else {
                    return Ok(json!({"status":404}));
                };
                match action {
                    Action::Inspect | Action::Output => e.job_view(j, action == Action::Output),
                    Action::Remove => {
                        if sessions.contains_key(&j.id)
                            || tickets
                                .iter()
                                .any(|(k, t)| t.container == j.id && sessions.contains_key(k))
                        {
                            return Ok(conflict);
                        }
                        if j.invocation.is_some() && e.job_view(j, false)?["clean"] != true {
                            return Ok(conflict);
                        }
                        let tx = e.db.unchecked_transaction()?;
                        ensure!(tx.execute("UPDATE standalone_attachments SET released=1 WHERE container=? AND released=0",[&j.id])? == j.resources.volumes.len());
                        ensure!(
                            tx.execute(
                                "UPDATE standalone SET retired=1 WHERE id=? AND retired=0",
                                [&j.id]
                            )? == 1
                        );
                        tx.commit()?;
                        Ok(json!({"status":204}))
                    }
                    Action::Stop => {
                        let Some(id) = &j.invocation else {
                            return Ok(conflict);
                        };
                        let (i, mut p) = e.load(id)?.context("missing attempt")?;
                        ensure!(
                            i.workload == format!("job-{}", &j.id[..24])
                                && i.revision == j.revision
                        );
                        if !i.service {
                            return Ok(denied);
                        }
                        if !matches!(p.phase.as_str(), "running" | "stopping" | "exited") {
                            return Ok(conflict);
                        }
                        ensure!(e.db.execute("UPDATE standalone SET manual=1,drained=0 WHERE id=? AND invocation=? AND retired=0",params![j.id,id])?==1);
                        if p.phase == "exited" && p.clean {
                            if j.pending(e, &i, &p)? {
                                return Ok(json!({"status":204}));
                            }
                            return Ok(json!({"status":304}));
                        }
                        if !matches!(p.phase.as_str(), "running" | "stopping") {
                            return Ok(conflict);
                        }
                        if !p.stop {
                            p.stop = true;
                            e.save(&i, &p)?;
                        }
                        Ok(json!({"status":202,"id":j.id}))
                    }
                    Action::Start => {
                        if !activation.as_ref().is_some_and(|m| self.scope.allows(m, j)) {
                            return Ok(denied);
                        }
                        if j.terminal.is_some()
                            && (!sessions.contains_key(&j.id) || !terminal::owned(&j.id[..32]))
                        {
                            return Ok(conflict);
                        }
                        if j.invocation.is_some() || e.active()?.len() >= profile::capacity() {
                            return Ok(conflict);
                        }
                        self.launch(e, j, false)
                    }
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn exits_are_not_inferred_from_output() {
        assert_eq!(exit_code(&json!({"kind":"exited","code":37})).unwrap(), 37);
        assert_eq!(
            exit_code(&json!({"kind":"killed","status":"KILL"})).unwrap(),
            137
        );
        assert!(exit_code(&json!({"kind":"killed","status":"0"})).is_err());
        assert!(exit_code(&json!({"kind":"exited"})).is_err());
    }
    #[test]
    fn public_requires_policy_and_exact_review() {
        let mut p:hub::Policy=serde_json::from_str(r#"{"repositories":["*"],"require_digest":false,"allow_defaults":false,"allow_commands":true,"allow_terminal":false}"#).unwrap();
        let scope = Scope::Public;
        assert_eq!(
            scope.source(&p, "docker.io/example/tool:1").as_deref(),
            Some("example/tool:1")
        );
        assert!(scope.source(&p, "example.org/tool:1").is_none());
        let job = Job {
            life: Default::default(),
            id: "a".repeat(64),
            resources: Default::default(),

            name: String::new(),
            image: "library/alpine:3.22".into(),
            revision: format!("sha256:{}", "a".repeat(64)),
            terminal: None,
            argv: vec!["sh".into(), "-c".into(), "echo custom".into()],
            invocation: None,
            created: 0,
        };
        let marker = format!("{} {}\n", job.image, job.revision);
        assert!(scope.approved(&marker, &job));
        assert!(!scope.approved("", &job));
        assert!(!scope.approved(&marker.replace("alpine", "other"), &job));
        assert!(!scope.approved(&marker.replace("aaaa", "bbbb"), &job));
        assert!(scope.permits(&p, &job.argv));
        assert!(!scope.permits(&p, &[]));
        assert!(!scope.permits(&p, &["echo".into(), "a\nb".into()]));
        assert!(!scope.permits(&p, &["x".repeat(257)]));
        assert!(!Scope::Fixed(job.image.clone()).permits(&p, &job.argv));
        p.allow_commands = false;
        assert!(!scope.permits(&p, &job.argv));
    }
    #[test]
    fn resource_grants() -> Result<()> {
        let mut p: hub::Policy = serde_json::from_str(
            r#"{"repositories":["library/alpine"],"require_digest":false,"allow_defaults":false,"allow_commands":true,"allow_terminal":false,"environment":["MESSAGE"]}"#,
        )?;
        let mut j = Job {
            life: Default::default(),
            id: "a".repeat(64),
            name: "web".into(),
            image: "alpine".into(),
            revision: String::new(),
            argv: vec![],
            terminal: None,
            resources: Resources {
                env: vec!["MESSAGE=a=b".into()],
                ..Default::default()
            },

            invocation: None,
            created: 0,
        };
        assert!(options(&p, &j).is_err());
        p.job_volume = Some("demo-data".into());
        let launch = options(&p, &j)?;
        assert_eq!(launch.env, ["MESSAGE=a=b"]);
        assert!(launch.network.is_none());
        for bad in [
            "MESSAGE",
            "MESSAGE=again",
            "UNKNOWN=1",
            "LD_PRELOAD=1",
            "MESSAGE=\n",
        ] {
            j.resources.env.push(bad.into());
            assert!(options(&p, &j).is_err());
            j.resources.env.pop();
        }
        j.resources.ports.push(api::jobs::Port {
            host: 18080,
            target: 8080,
        });
        assert!(options(&p, &j).is_err());
        p.allow_private_network = true;
        assert!(options(&p, &j).is_err());
        p.allow_loopback_publish = true;
        assert_eq!(options(&p, &j)?.network.as_deref(), Some("private"));
        j.resources.volumes.push(api::jobs::Mount {
            target: "/data".into(),
            name: "other".into(),
            readonly: false,
        });
        assert!(options(&p, &j).is_err());
        j.resources.volumes[0].name = "demo-data".into();
        assert!(options(&p, &j).is_ok());
        p.job_volume = None;
        p.job_volumes = [
            ("demo-data".into(), "/data".into()),
            ("demo-assets".into(), "/assets".into()),
        ]
        .into();
        p.job_ports = vec![
            api::jobs::Port {
                host: 18080,
                target: 8081,
            },
            api::jobs::Port {
                host: 18081,
                target: 8080,
            },
        ];
        assert!(options(&p, &j).is_err());
        j.resources.ports = p.job_ports.clone();
        j.resources.volumes.push(api::jobs::Mount {
            name: "demo-assets".into(),
            target: "/assets".into(),
            readonly: true,
        });
        j.resources.detached = true;
        assert!(options(&p, &j).is_ok());
        j.resources.volumes[1].name = "demo-data".into();
        assert!(options(&p, &j).is_err());
        j.resources.volumes[1].name = "demo-assets".into();
        j.resources.ports[0].target = 8080;
        assert!(options(&p, &j).is_err());
        j.resources.ports = p.job_ports.clone();
        j.terminal = Some([24, 80]);
        assert!(options(&p, &j).is_err());
        Ok(())
    }
    #[test]
    fn literal_commands_and_names() {
        assert!(allowed(&["echo".into(), "skifflet".into()]));
        assert!(!allowed(&["sh".into(), "-c".into(), "id".into()]));
        assert!(!allowed(&["echo".into(), "other".into()]));
        assert!(valid("job-1"));
        for name in ["", "../x", "a/b", "/var/run", "-a"] {
            assert!(!valid(name));
        }
    }
}
