use super::*;
use host::fields;
use rusqlite::{params, Connection, OptionalExtension};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

pub(crate) fn fs2_available() -> Result<u64> {
    let path = std::ffi::CString::new(BASE)?;
    let mut info = std::mem::MaybeUninit::<libc::statvfs>::uninit();
    // statvfs initializes the entire output on success.
    ensure!(unsafe { libc::statvfs(path.as_ptr(), info.as_mut_ptr()) } == 0);
    let info = unsafe { info.assume_init() };
    Ok(info.f_bavail.saturating_mul(info.f_frsize))
}

fn uuid() -> Result<String> {
    Ok(fs::read_to_string("/proc/sys/kernel/random/uuid")?
        .trim()
        .replace('-', ""))
}

#[derive(Serialize, Deserialize, PartialEq)]
pub struct Intent {
    pub id: String,
    instance: String,
    workload: String,
    pub boot: String,
    pub profile: String,
    pub fixture: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub storage: Option<profile::Attachment>,
    #[cfg(feature = "network")]
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub mounts: Option<mounts::Mounts>,
    #[cfg(feature = "network")]
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub network: Option<String>,
    #[cfg(feature = "network")]
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub setting: Option<String>,
    #[cfg(feature = "network")]
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub probe: Option<api::Probe>,
    #[cfg(feature = "network")]
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub process: Option<oci::Process>,
    #[cfg(feature = "network")]
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub terminal: Option<String>,
    #[cfg(feature = "network")]
    #[serde(default)]
    pub capture: bool,
    #[cfg(feature = "network")]
    #[serde(default)]
    pub terminal_job: bool,
    #[cfg(feature = "network")]
    #[serde(default)]
    pub service: bool,
    #[cfg(feature = "network")]
    #[serde(default)]
    pub job_init: bool,
    #[cfg(feature = "network")]
    #[serde(default)]
    pub job_links: Option<api::Links>,
    #[cfg(feature = "network")]
    #[serde(default)]
    pub options: api::Launch,
    config_digest: String,
    revision: String,
    schema: u8,
}
impl Intent {
    pub fn dir(&self) -> PathBuf {
        Path::new(BASE).join(&self.id)
    }
    pub fn unit(&self) -> String {
        format!("skifflet-{}.service", self.id)
    }
    pub fn env(&self) -> [(&str, &str); 3] {
        [
            ("STAGE1_ID", &self.id),
            ("STAGE1_CASE", &self.profile),
            ("STAGE1_FIXTURE", &self.fixture),
        ]
    }
    fn new(name: &str, mode: &str, storage: Option<profile::Attachment>) -> Result<Self> {
        let mut i = Self {
            id: uuid()?,
            instance: uuid()?,
            workload: name.into(),
            boot: boot()?,
            profile: mode.into(),
            fixture: String::new(),
            storage,
            #[cfg(feature = "network")]
            mounts: None,
            #[cfg(feature = "network")]
            network: None,
            #[cfg(feature = "network")]
            setting: None,
            #[cfg(feature = "network")]
            probe: None,
            #[cfg(feature = "network")]
            process: None,
            #[cfg(feature = "network")]
            terminal: None,
            #[cfg(feature = "network")]
            capture: false,
            #[cfg(feature = "network")]
            terminal_job: false,
            #[cfg(feature = "network")]
            service: false,
            #[cfg(feature = "network")]
            job_init: false,
            #[cfg(feature = "network")]
            job_links: None,
            #[cfg(feature = "network")]
            options: api::Launch::default(),
            config_digest: String::new(),
            revision: profile::revision(mode)?,
            schema: 1,
        };
        i.fixture = i.verify_source()?;
        i.config_digest = digest(i.config());
        Ok(i)
    }
}

#[derive(Serialize, Deserialize, Default)]
struct Progress {
    phase: String,
    stop: bool,
    #[cfg(feature = "network")]
    #[serde(default)]
    route_lost: bool,
    remove: bool,
    clean: bool,
    events: BTreeMap<String, String>,
    result: Option<Value>,
}
impl Progress {
    fn view(&self, i: &Intent) -> Value {
        let instance = self.events.contains_key("created").then_some(&i.instance);
        let mut view = json!({"invocation":i.id,"workload":i.workload,"revision":i.revision,"instance":instance,
        "phase":self.phase,"stop_requested":self.stop,"cleanup_requested":self.remove,"clean":self.clean,
        "result":self.result,"evidence":self.events.keys().collect::<Vec<_>>()});
        i.describe_main(&mut view);
        view
    }
    fn manager(&self) -> Result<String> {
        let f = fields(
            self.events
                .get("launcher")
                .ok_or(anyhow::anyhow!("no launcher"))?,
        )?;
        Ok(f["manager"].clone())
    }

    // Validate all changes against an independent copy before committing them.
    fn import(&mut self, i: &Intent) -> Result<()> {
        let d = i.dir();
        ensure!(serde_json::from_slice::<Intent>(&fs::read(d.join("intent"))?)? == *i);
        // Read newest files first so an event cannot outrun its prerequisites.
        let mut snapshot = Vec::new();
        for key in [
            "launcher", "created", "armed", "handoff", "decision", "start", "result",
        ]
        .into_iter()
        .rev()
        {
            let p = d.join(key);
            if !p.try_exists()? {
                continue;
            }
            snapshot.push((key, fs::read_to_string(p)?));
        }
        for (key, raw) in snapshot.into_iter().rev() {
            if let Some(saved) = self.events.get(key) {
                ensure!(saved == &raw);
                continue;
            }
            let f = fields(&raw)?;
            ensure!(f.get("invocation") == Some(&i.id) && f.get("boot") == Some(&i.boot));
            let manager = f.get("manager").ok_or(anyhow::anyhow!("manager"))?;
            ensure!(token(manager));
            if key != "launcher" {
                ensure!(self.manager()? == *manager);
            }
            match key {
                "launcher" | "created" => {
                    ensure!(f
                        .get("pid")
                        .and_then(|s| s.parse::<i32>().ok())
                        .is_some_and(|x| x > 1));
                    if key == "created" {
                        ensure!(f.get("start").and_then(|s| s.parse::<u64>().ok()).is_some());
                    }
                }
                "result" => {
                    ensure!(
                        f.get("writer")
                            == Some(&format!("0::/skifflet.slice/{}/.control", i.unit()))
                    );
                    let kind = f.get("kind").ok_or(anyhow::anyhow!("kind"))?;
                    let status = f.get("status").ok_or(anyhow::anyhow!("status"))?;
                    let cause = f.get("result").ok_or(anyhow::anyhow!("result"))?;
                    let code = if kind == "exited" {
                        Some(status.parse::<u8>()?)
                    } else {
                        None
                    };
                    ensure!(
                        matches!(kind.as_str(), "exited" | "killed" | "dumped")
                            && !status.is_empty()
                    );
                    let source = if !self.events.contains_key("handoff") {
                        "launcher"
                    } else if !self.events.contains_key("start") {
                        "init"
                    } else {
                        "main"
                    };
                    self.result = Some(
                        json!({"source":source,"kind":kind,"status":status,"code":code,"service":cause}),
                    );
                }
                _ => {
                    let created = self
                        .events
                        .get("created")
                        .ok_or(anyhow::anyhow!("missing creation"))?;
                    ensure!(raw.starts_with(created));
                    if key == "decision" {
                        ensure!(matches!(
                            f.get("winner").map(String::as_str),
                            Some("cancel" | "release")
                        ));
                    }
                    if key == "start" {
                        ensure!(
                            self.events.contains_key("handoff")
                                && self
                                    .events
                                    .get("decision")
                                    .is_some_and(|x| x.contains("winner=release\n"))
                        );
                    }
                }
            }
            self.events.insert(key.into(), raw);
        }
        Ok(())
    }
}

pub struct Engine {
    pub(super) db: Connection,
    #[cfg(feature = "network")]
    network: network::Network,
    boot: String,
}

#[cfg(feature = "catalog")]
#[path = "../../stage10/export.rs"]
mod export;
#[cfg(feature = "network")]
#[path = "../../../crates/engine/src/project.rs"]
mod project;
const SQL:&str="
CREATE TABLE IF NOT EXISTS meta(profile TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS attempts(
 id TEXT PRIMARY KEY, name TEXT NOT NULL, intent TEXT NOT NULL, progress TEXT NOT NULL, resolved INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS one_open ON attempts(name) WHERE resolved=0;
CREATE TABLE IF NOT EXISTS receipts(
 uid INTEGER NOT NULL, name TEXT NOT NULL, key TEXT NOT NULL, input TEXT NOT NULL,
 id TEXT NOT NULL REFERENCES attempts(id), PRIMARY KEY(uid,name,key)
);";

fn checkpoint(name: &str) -> Result<()> {
    if !profile::TRIAL_FAULTS {
        return Ok(());
    }
    // A root-only one-shot test barrier. No request argument can enable it.
    let p = Path::new(BASE).join(format!("pause-{name}"));
    if p.try_exists()? {
        fs::remove_file(p)?;
        unsafe {
            libc::raise(libc::SIGSTOP);
        }
    }
    Ok(())
}

impl Engine {
    pub fn open() -> Result<Self> {
        let db = Connection::open(Path::new(BASE).join("ledger.db"))?;
        db.busy_timeout(Duration::from_millis(80))?;
        db.execute_batch(
            "PRAGMA foreign_keys=ON; PRAGMA journal_mode=DELETE; PRAGMA synchronous=EXTRA;",
        )?;
        for (k, v) in [
            ("foreign_keys", "1"),
            ("journal_mode", "delete"),
            ("synchronous", "3"),
        ] {
            let got: String = db.query_row(
                &format!("SELECT CAST({k} AS TEXT) FROM pragma_{k}"),
                [],
                |r| r.get(0),
            )?;
            ensure!(got == v);
        }
        db.execute_batch(SQL)?;
        let profile = profile::deployment()?;
        db.execute(
            "INSERT INTO meta SELECT ?1 WHERE NOT EXISTS(SELECT 1 FROM meta)",
            [&profile],
        )?;
        ensure!(
            db.query_row("SELECT profile FROM meta", [], |r| r.get::<_, String>(0))? == profile,
            "profile changed"
        );
        Ok(Self {
            db,
            boot: boot()?,
            #[cfg(feature = "network")]
            network: Default::default(),
        })
    }
    fn load(&self, id: &str) -> Result<Option<(Intent, Progress)>> {
        let row = self
            .db
            .query_row(
                "SELECT intent,progress FROM attempts WHERE id=?1",
                [id],
                |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
            )
            .optional()?;
        let Some((spec, data)) = row else {
            return Ok(None);
        };
        let i: Intent = serde_json::from_str(&spec)?;
        ensure!(
            i.id == id
                && token(id)
                && i.revision == profile::revision(&i.profile)?
                && i.config_digest == digest(i.config())
        );
        Ok(Some((i, serde_json::from_str(&data)?)))
    }
    fn save(&self, i: &Intent, p: &Progress) -> Result<()> {
        let tx = self.db.unchecked_transaction()?;
        tx.execute(
            "UPDATE attempts SET progress=?1,resolved=?2 WHERE id=?3",
            params![
                serde_json::to_string(p)?,
                p.result.is_some() && p.phase != "quarantine",
                i.id
            ],
        )?;
        if p.result.is_some() {
            checkpoint("import")?;
        }
        tx.commit()?;
        Ok(())
    }
    fn active(&self) -> Result<Vec<String>> {
        let mut q=self.db.prepare("SELECT id FROM attempts WHERE resolved=0 OR (json_extract(progress,'$.remove') AND NOT json_extract(progress,'$.clean')) ORDER BY rowid")?;
        let rows = q.query_map([], |r| r.get(0))?;
        Ok(rows.collect::<rusqlite::Result<_>>()?)
    }
    pub fn tick(&self) -> Result<()> {
        for id in self.active()? {
            if let Err(e) = self.reconcile(&id) {
                #[cfg(feature = "network")]
                self.network.withdraw(&id);
                eprintln!("attempt {id} {e:#}");
            }
        }
        #[cfg(feature = "network")]
        self.project_tick()?;
        Ok(())
    }
    fn reconcile(&self, id: &str) -> Result<()> {
        let Some((i, mut p)) = self.load(id)? else {
            return Ok(());
        };
        if p.phase == "quarantine" || p.phase == "held" {
            return Ok(());
        }
        #[cfg(feature = "network")]
        if p.phase == "requested" && i.options.network.is_some() && !self.network.reserved(&i) {
            // No manager call was made. A lost reservation must not launch on recovery.
            p.clean = true;
            p.result = Some(json!({"source":"controller","kind":"cancelled"}));
            p.phase = "exited".into();
            return self.save(&i, &p);
        }
        let old = serde_json::to_string(&p)?;
        let d = i.dir();
        if d.join("intent").try_exists()? {
            let mut next: Progress = serde_json::from_str(&old)?;
            if let Err(e) = next.import(&i) {
                eprintln!("untrusted evidence {id} {e:#}");
                #[cfg(feature = "network")]
                self.network.withdraw(id);
                p.phase = "quarantine".into();
                return self.save(&i, &p);
            }
            p = next;
        }
        #[cfg(feature = "network")]
        if let Some(owner) = &i.terminal {
            if !terminal::owned(owner) {
                p.stop = true;
                p.remove = true;
                terminal::discard(owner);
            }
        }
        if p.result.is_some() {
            #[cfg(feature = "network")]
            self.network.withdraw(id);
            p.phase = "exited".into();
            if p.remove && !p.clean && host::absent(&i)? {
                if d.join("runtime").join(id).try_exists()? {
                    host::helper(&i, &p.manager()?, "cleanup")?;
                }
                checkpoint("cleanup")?;
                ensure!(fs::read_dir(d.join("runtime"))?.next().is_none());
                i.discard_root()?;
                p.clean = true;
            }
        } else if i.boot != self.boot {
            p.phase = "interrupted".into();
        } else if p.phase == "requested" {
            // Never replay an ambiguous manager submission after a crash.
            p.phase = "creating".into();
            self.save(&i, &p)?;
            host::launch(&i)?;
            return Ok(());
        } else if host::absent(&i)? {
            #[cfg(feature = "network")]
            self.network.withdraw(id);
            p.phase = "unknown".into();
        } else if let Some(created) = p.events.get("created") {
            if old != serde_json::to_string(&p)? {
                self.save(&i, &p)?;
            }
            let f = fields(created)?;
            if !d.join("checked").try_exists()? && !p.events.contains_key("armed") {
                host::arm(&i, created)?;
                p.phase = "created".into();
            } else if p.events.contains_key("handoff") {
                let waiting = !p.events.contains_key("start");
                let current = host::live(&i, &f, waiting).is_ok();
                #[cfg(feature = "network")]
                // A dead main also closes the relay. Wait for its exit evidence
                // instead of recording a synthetic operator stop.
                if current && !waiting && self.network.lost(&i) {
                    // A lost listener requires a fresh lease and invocation.
                    // Persist the cause before signalling the verified old owner.
                    if i.service && !p.stop && p.phase == "running" {
                        p.route_lost = true;
                        p.stop = true;
                        self.save(&i, &p)?;
                    }
                    p.stop = true;
                }
                if current && waiting && !d.join("observed").try_exists()? {
                    if profile::TRIAL_FAULTS && d.join("hold").try_exists()? && !p.stop {
                        return Ok(());
                    }
                    #[cfg(feature = "network")]
                    if !p.stop {
                        if let Err(err) = self.network.attach(&i, &f) {
                            eprintln!("attachment {id}: {err:#}");
                            self.network.withdraw(id);
                            p.stop = true;
                        }
                    }
                    if p.stop && !p.events.contains_key("decision") {
                        host::helper(&i, &p.manager()?, "cancel")?;
                    }
                    host::publish(&d, "observed", "verified")?;
                }
                p.phase = if p.stop {
                    if current && (!waiting || d.join("refused").try_exists()?) {
                        host::stop(&i, &p.manager()?)?;
                    }
                    "stopping"
                } else if current && !waiting {
                    "running"
                } else {
                    "starting"
                }
                .into();
            }
        }
        if serde_json::to_string(&p)? != old {
            self.save(&i, &p)?;
        }
        Ok(())
    }

    // Only the privileged trial can constrain this connection. Exercise a real
    // SQLITE_FULL rollback without filling the guest filesystem.
    fn exercise_quota(&self) -> Result<()> {
        let previous: u64 = self
            .db
            .pragma_query_value(None, "max_page_count", |r| r.get(0))?;
        let pages: u64 = self
            .db
            .pragma_query_value(None, "page_count", |r| r.get(0))?;
        let _: u64 = self
            .db
            .query_row(&format!("PRAGMA max_page_count={pages}"), [], |r| r.get(0))?;
        let result = (|| -> rusqlite::Result<()> {
            let tx = self.db.unchecked_transaction()?;
            tx.execute("INSERT INTO meta VALUES (zeroblob(1048576))", [])?;
            tx.rollback()
        })();
        let _: u64 = self
            .db
            .query_row(&format!("PRAGMA max_page_count={previous}"), [], |r| {
                r.get(0)
            })?;
        ensure!(
            matches!(result,Err(rusqlite::Error::SqliteFailure(ref e,_)) if e.code==rusqlite::ErrorCode::DiskFull),
            "unexpected quota outcome"
        );
        anyhow::bail!("SQLITE_FULL")
    }

    /// Native invocation history, including cleaned attempts. Never reuse a
    /// page offset after a newer invocation arrives.
    #[allow(dead_code)]
    pub fn history(&self, before: Option<&str>, limit: u8) -> Result<Value> {
        let rejected = || json!({"outcome":"rejected","reason":"invalid history cursor or limit"});
        if !(1..=32).contains(&limit) {
            return Ok(rejected());
        }
        let bound = match before {
            None => i64::MAX,
            Some(id) if token(id) => match self
                .db
                .query_row("SELECT rowid FROM attempts WHERE id=?", [id], |r| r.get(0))
                .optional()?
            {
                Some(n) => n,
                None => return Ok(rejected()),
            },
            _ => return Ok(rejected()),
        };
        let mut q = self
            .db
            .prepare("SELECT id FROM attempts WHERE rowid<? ORDER BY rowid DESC LIMIT ?")?;
        let mut items: Vec<Value> = vec![];
        let mut next = None;
        for row in q.query_map(params![bound, u16::from(limit) + 1], |r| {
            r.get::<_, String>(0)
        })? {
            let id = row?;
            if items.len() == usize::from(limit) {
                next = Some(items[items.len() - 1]["invocation"].clone());
                break;
            }
            let (i, p) = self
                .load(&id)?
                .ok_or_else(|| anyhow::anyhow!("missing attempt"))?;
            items.push(p.view(&i));
        }
        Ok(json!({"outcome":"ok","items":items,"next":next}))
    }

    // The preview embeds this controller. The historical binaries have no rmi.
    #[allow(dead_code)]
    pub fn image_in_use(&self, revision: &str) -> Result<bool> {
        self.referenced(|i| i.revision == revision)
    }
    pub(super) fn referenced(&self, matches: impl Fn(&Intent) -> bool) -> Result<bool> {
        let mut q = self.db.prepare("SELECT id,resolved FROM attempts")?;
        for row in q.query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, bool>(1)?)))? {
            let (id, resolved) = row?;
            let (i, p) = self
                .load(&id)?
                .ok_or_else(|| anyhow::anyhow!("missing attempt"))?;
            if matches(&i) && (!resolved || !p.clean) {
                return Ok(true);
            }
        }
        Ok(false)
    }

    pub fn handle(&self, a: &[String]) -> Result<Value> {
        self.handle_checked(
            a,
            #[cfg(feature = "network")]
            api::Launch::default(),
            || Ok(true),
        )
    }

    pub fn handle_checked(
        &self,
        a: &[String],
        #[cfg(feature = "network")] mut options: api::Launch,
        admitted: impl FnOnce() -> Result<bool>,
    ) -> Result<Value> {
        let rejected = || json!({"outcome":"rejected","reason":"unsupported command or target"});
        let args: Vec<_> = a.iter().map(String::as_str).collect();
        let (name, mode, key, prev) = match args.as_slice() {
            ["ps"] => {
                let mut rows = Vec::new();
                for id in self.active()? {
                    if let Some((i, p)) = self.load(&id)? {
                        let view = p.view(&i);
                        #[cfg(feature = "network")]
                        let view = {
                            let mut view = view;
                            self.network.inspect(&i, &mut view);
                            view
                        };
                        rows.push(view);
                    }
                }
                return Ok(json!({"outcome":"ok","items":rows}));
            }
            [op @ ("logs" | "inspect" | "wait"), id] if token(id) => {
                let Some((i, p)) = self.load(id)? else {
                    return Ok(rejected());
                };
                if *op == "logs" {
                    if !p.events.contains_key("launcher") {
                        return Ok(json!({"outcome":"unknown","coverage":"missing","lines":[]}));
                    }
                    return host::logs(&i, &p.manager()?);
                }
                let mut view = p.view(&i);
                #[cfg(feature = "network")]
                self.network.inspect(&i, &mut view);
                view["outcome"] = json!(match p.phase.as_str() {
                    "quarantine" => "quarantine",
                    "interrupted" | "unknown" => "unknown",
                    "exited" => "complete",
                    _ if *op == "wait" => "pending",
                    _ => "ok",
                });
                return Ok(view);
            }
            #[cfg(feature = "network")]
            ["terminal", name, "--revision", _, "--request", key, "sh"]
                if token(key) && oci::find(name).is_some_and(|a| a.shell()) =>
            {
                (
                    name.to_string(),
                    oci::reference(name).context("missing digest")?,
                    *key,
                    None,
                )
            }
            ["run", name, "--revision", _, "--request", key, command @ ..] => {
                let Some(mode) = profile::resolve(name, command) else {
                    return Ok(rejected());
                };
                #[cfg(feature = "network")]
                let name = network::workload(name, mode);
                (name.to_string(), mode, *key, None)
            }
            ["stop" | "rm", id, "--request", key] if token(id) => {
                let Some((i, p)) = self.load(id)? else {
                    return Ok(rejected());
                };
                #[cfg(feature = "network")]
                if matches!(
                    i.profile.as_str(),
                    network::DB | network::FRONT | network::REDIS | network::NGINX
                ) {
                    return Ok(rejected());
                }
                (i.workload.clone(), "", *key, Some((i, p)))
            }
            _ => return Ok(rejected()),
        };
        if key.is_empty()
            || key.len() > 64
            || !key
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"-_".contains(&b))
        {
            return Ok(rejected());
        }
        #[cfg(not(feature = "network"))]
        let canonical = serde_json::to_string(a)?;
        #[cfg(feature = "network")]
        let canonical = {
            if options.network.is_some() && (a[0] != "run" || !lan::offline()) {
                return Ok(rejected());
            }
            if options != api::Launch::default()
                && !(oci::find(mode).is_some()
                    && hub::policy().is_some_and(|policy| policy.grants(&options)))
            {
                return Ok(json!({"outcome":"rejected","reason":"denied launch options"}));
            }
            options.env.sort();
            serde_json::to_string(&(a, &options))?
        };
        let receipt = |id: &str| json!({"outcome":"accepted","invocation":id,"key":key,"workload":name,"operation":a[0]});
        let conflict =
            || json!({"outcome":"conflict","reason":"different input or unresolved attempt"});
        // Only uid 0 is admitted by this profile.
        if let Some((input, id)) = self
            .db
            .query_row(
                "SELECT input,id FROM receipts WHERE uid=0 AND name=? AND key=?",
                params![name, key],
                |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
            )
            .optional()?
        {
            return Ok(if canonical == input {
                receipt(&id)
            } else {
                conflict()
            });
        }
        #[cfg(feature = "network")]
        let mut lease = None;
        let (i, p, new) = if let Some((i, mut p)) = prev {
            if p.phase == "quarantine" || (a[0] == "rm" && p.result.is_none()) {
                return Ok(conflict());
            }
            if a[0] == "rm" {
                p.remove = true;
            } else if p.result.is_none() {
                p.stop = true;
            }
            (i, p, false)
        } else {
            if a[3] != profile::revision(mode)? || !admitted()? {
                return Ok(rejected());
            }
            if self.db.query_row(
                "SELECT count(*) FROM attempts WHERE name=? AND resolved=0",
                [&name],
                |r| r.get::<_, u64>(0),
            )? > 0
                || self.active()?.len() >= profile::capacity()
            {
                return Ok(conflict());
            }
            // Reserve guest headroom for evidence and independent termination.
            ensure!(fs2_available()? > 1 << 30, "low disk space");
            if profile::TRIAL_FAULTS && Path::new(BASE).join("quota").try_exists()? {
                self.exercise_quota()?;
                anyhow::bail!("quota test did not exhaust storage")
            }
            if let Some(refusal) = profile::refusal(mode)? {
                return Ok(refusal);
            }
            let storage = profile::attachment(self, &args[6..])?;
            let i = Intent::new(&name, mode, storage)?;
            #[cfg(feature = "network")]
            let i = {
                let mut i = i;
                if oci::find(mode).is_some() {
                    ensure!(i.storage.is_none());
                    i.options = options;
                    i.terminal = (a[0] == "terminal").then(|| key.to_owned());
                    let process = match store::process(
                        mode,
                        &a[6..],
                        i.terminal.is_some(),
                        &i.options,
                    ) {
                        Ok(p) => p,
                        Err(err) if hub::policy().is_some() => {
                            eprintln!("public process validation failed: {err:#}");
                            return Ok(
                                json!({"outcome":"rejected","reason":"cannot verify image or command"}),
                            );
                        }
                        Err(err) => return Err(err),
                    };
                    i.process = Some(process);
                }
                lease = match self.network.reserve(&mut i) {
                    Ok(lease) => lease,
                    Err(e) => {
                        eprintln!("network admission: {e:#}");
                        return Ok(
                            json!({"outcome":"conflict","reason":"network or publication unavailable"}),
                        );
                    }
                };
                i.config_digest = digest(i.config());
                i
            };
            (
                i,
                Progress {
                    phase: "requested".into(),
                    ..Default::default()
                },
                true,
            )
        };
        let tx = self.db.unchecked_transaction()?;
        let data = serde_json::to_string(&p)?;
        if new {
            tx.execute(
                "INSERT INTO attempts(id,name,intent,progress) VALUES(?,?,?,?)",
                params![i.id, name, serde_json::to_string(&i)?, data],
            )?;
        } else {
            tx.execute(
                "UPDATE attempts SET progress=? WHERE id=?",
                params![data, i.id],
            )?;
        }
        tx.execute(
            "INSERT INTO receipts VALUES(0,?,?,?,?)",
            params![name, key, canonical, i.id],
        )?;
        checkpoint("commit")?;
        tx.commit()?;
        #[cfg(feature = "network")]
        self.network.commit(lease);
        checkpoint("reply")?;
        Ok(receipt(&i.id))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn receipts_and_workload_exclusion() -> Result<()> {
        let db = Connection::open_in_memory()?;
        db.execute_batch(SQL)?;
        db.execute("INSERT INTO attempts VALUES ('a','one','{}','{}',0)", [])?;
        assert!(db
            .execute("INSERT INTO attempts VALUES ('b','one','{}','{}',0)", [])
            .is_err());
        db.execute("INSERT INTO receipts VALUES (0,'one','k','input','a')", [])?;
        db.execute("UPDATE attempts SET resolved=1", [])?;
        db.execute("INSERT INTO attempts VALUES ('b','one','{}','{}',0)", [])?;
        assert!(db
            .execute("INSERT INTO receipts VALUES (0,'one','k','other','b')", [])
            .is_err());
        Ok(())
    }

    #[test]
    fn quota_fails_without_committing() -> Result<()> {
        let db = Connection::open_in_memory()?;
        db.execute_batch(SQL)?;
        let e = Engine {
            db,
            boot: String::new(),
            #[cfg(feature = "network")]
            network: Default::default(),
        };
        assert_eq!(e.exercise_quota().unwrap_err().to_string(), "SQLITE_FULL");
        assert_eq!(
            e.db.query_row("SELECT count(*) FROM meta", [], |r| r.get::<_, i32>(0))?,
            0
        );
        e.db.execute("INSERT INTO meta VALUES(zeroblob(1048576))", [])?;
        Ok(())
    }

    #[test]
    fn validation_precedes_admission() -> Result<()> {
        let e = Engine {
            db: Connection::open_in_memory()?,
            boot: String::new(),
            #[cfg(feature = "network")]
            network: Default::default(),
        };
        e.db.execute_batch(SQL)?;
        for bad in [
            "run ../../other --revision v1 --request a",
            "run job-zero --revision v1 --request ..",
            "run job-zero --revision v2 --request b",
            "stop example --request k",
            "cleanup",
            "controller",
        ] {
            let args: Vec<_> = bad.split_whitespace().map(String::from).collect();
            assert_eq!(e.handle(&args)?["outcome"], "rejected");
        }
        assert!(e.active()?.is_empty());
        Ok(())
    }
}
