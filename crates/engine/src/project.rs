//! One active project from a reviewed set. All mutations run on the controller's serial
//! request loop. No transaction spans a process launch or a readiness wait.
use super::*;
use api::ComposeAction;
#[path = "idle.rs"]
mod idle;
#[path = "oci_project.rs"]
mod oci_project;

const DATA: &str = "counter_data";
const PROJECT_SQL: &str = "
CREATE TABLE IF NOT EXISTS compose_runs(
 generation TEXT PRIMARY KEY, revision TEXT NOT NULL, volume TEXT NOT NULL,
 db TEXT UNIQUE NOT NULL REFERENCES attempts(id),
 web TEXT UNIQUE REFERENCES attempts(id), phase TEXT NOT NULL, deadline INTEGER NOT NULL, project TEXT NOT NULL, retries INTEGER NOT NULL, settings TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS compose_receipts(
 request TEXT NOT NULL, project TEXT NOT NULL, action TEXT NOT NULL, generation TEXT,
 outcome TEXT NOT NULL, settings TEXT NOT NULL, PRIMARY KEY(project, request));";

struct Run {
    generation: String,
    revision: String,
    volume: String,
    db: String,
    web: Option<String>,
    phase: String,
    deadline: i64,
    project: String,
    retries: u8,
    settings: Option<api::Settings>,
}

// Only bounds the project readiness wait. Running services have no such timer.
fn now_ms() -> Result<i64> {
    let mut time = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    // SAFETY: time points to one initialized timespec.
    ensure!(unsafe { libc::clock_gettime(libc::CLOCK_BOOTTIME, &mut time) } == 0);
    Ok(time.tv_sec * 1000 + time.tv_nsec / 1_000_000)
}

// A marker is scoped to the systemd invocation by host::logs. Freshness
// uses the guest boot clock shared with the workload.
fn observation(lines: &Value, now: i64) -> &'static str {
    let Some(line) = lines.as_array().and_then(|a| {
        a.iter()
            .rev()
            .filter_map(Value::as_str)
            .find_map(|s| s.strip_prefix("skifflet-health "))
    }) else {
        return "starting";
    };
    let mut fields = line.split_ascii_whitespace();
    let Some(at) = fields.next().and_then(|s| s.parse::<i64>().ok()) else {
        return "unknown";
    };
    if at < 0 || at > now || now - at > 3500 {
        return "unknown";
    }
    match (fields.next(), fields.next(), fields.next()) {
        (Some("healthy"), Some("0"), None) => "healthy",
        (Some("healthy"), Some("1"), None) => "degraded",
        (Some("unhealthy"), Some(_), None) => "unhealthy",
        (Some("starting"), _, None) => "starting",
        _ => "unknown",
    }
}
fn health(i: &Intent, p: &Progress) -> Result<&'static str> {
    if p.phase != "running" || p.stop || p.result.is_some() {
        return Ok("unknown");
    }
    let evidence = host::logs(i, &p.manager()?)?;
    Ok(observation(&evidence["lines"], now_ms()?))
}

fn retryable(p: &Progress, tries: u8) -> bool {
    !p.stop
        && tries < 2
        && p.result.as_ref().is_some_and(|v| {
            v["source"] == "main"
                && ((v["kind"] == "exited" && v["code"].as_u64().is_some_and(|n| n > 0))
                    || v["kind"] == "killed"
                    || v["kind"] == "dumped")
        })
}
fn conflict(reason: &str) -> Value {
    json!({"outcome":"conflict","reason":reason})
}
fn queue(db: &Connection, i: &Intent) -> Result<()> {
    let progress = Progress {
        phase: "requested".to_owned(),
        ..Default::default()
    };
    db.execute(
        "INSERT INTO attempts(id,name,intent,progress) VALUES(?,?,?,?)",
        params![
            i.id,
            i.workload,
            serde_json::to_string(i)?,
            serde_json::to_string(&progress)?
        ],
    )?;
    Ok(())
}

impl Engine {
    pub fn init_projects(&self) -> Result<()> {
        self.db.execute_batch(PROJECT_SQL)?;
        self.db.execute_batch(oci_project::SCHEMA)?;
        Ok(())
    }
    fn latest(&self, project: Option<&str>) -> Result<Option<Run>> {
        let sql="SELECT generation,revision,volume,db,web,phase,deadline,project,retries,settings FROM compose_runs WHERE (?1 IS NULL OR project=?1) ORDER BY rowid DESC LIMIT 1";
        Ok(self
            .db
            .query_row(sql, [project], |r| {
                Ok(Run {
                    generation: r.get(0)?,
                    revision: r.get(1)?,
                    volume: r.get(2)?,
                    db: r.get(3)?,
                    web: r.get(4)?,
                    phase: r.get(5)?,
                    deadline: r.get(6)?,
                    project: r.get(7)?,
                    retries: r.get(8)?,
                    settings: serde_json::from_str(&r.get::<_, String>(9)?).map_err(|e| {
                        rusqlite::Error::FromSqlConversionFailure(
                            9,
                            rusqlite::types::Type::Text,
                            Box::new(e),
                        )
                    })?,
                })
            })
            .optional()?)
    }
    pub fn owns_volume(&self, id: &str) -> Result<bool> {
        Ok(self.db.query_row(
            "SELECT EXISTS(SELECT 1 FROM compose_runs WHERE volume=?)",
            [id],
            |r| r.get(0),
        )?)
    }
    pub fn project_down(&self) -> Result<bool> {
        Ok(self.oci_down()? && self.latest(None)?.is_none_or(|r| r.phase == "down"))
    }
    fn owned(&self, r: &Run, web: bool) -> Result<(Intent, Progress)> {
        let id = if web {
            r.web.as_ref().context("missing web")?
        } else {
            &r.db
        };
        let (i, p) = self.load(id)?.context("missing owned invocation")?;
        ensure!(
            i.network.as_ref() == Some(&r.db)
                && if r.project == "servers" {
                    let role = if web { network::NGINX } else { network::REDIS };
                    let settings = r.settings.as_ref().context("missing server settings")?;
                    i.profile == role
                        && i.workload == role
                        && i.storage.is_none()
                        && i.setting.as_ref()
                            == Some(if web { &settings.site } else { &settings.cache })
                } else if web {
                    i.profile == network::FRONT
                        && i.workload == "counter-web"
                        && i.storage.is_none()
                } else {
                    i.profile == network::DB
                        && i.workload == "counter-db"
                        && i.storage.as_ref().and_then(storage::Attachment::counter_id)
                            == Some(r.volume.as_str())
                },
            "project identity mismatch"
        );
        Ok((i, p))
    }
    fn project_view(
        &self,
        name: &str,
        run: Option<&Run>,
        logs: bool,
        filter: Option<&str>,
    ) -> Result<Value> {
        let mut rows = Vec::new();
        if let Some(r) = run.filter(|r| r.phase != "down") {
            let services = if name == "servers" {
                [("redis", false), ("nginx", true)]
            } else {
                [("db", false), ("web", true)]
            };
            for (name, web) in services {
                if (web && r.web.is_none()) || filter.is_some_and(|f| f != name) {
                    continue;
                }
                let (i, p) = self.owned(r, web)?;
                if p.clean {
                    continue;
                }
                let mut view = p.view(&i);
                self.network.inspect(&i, &mut view);
                let mut row = json!({"service":name,"invocation":i.id,"instance":view["instance"],
                    "phase":p.phase,"exit":view["result"]["code"],"published":view["network"]["published"]});
                if r.project == "servers" {
                    row["restarts"] = json!(if web { r.retries } else { 0 });
                    let limit = r
                        .settings
                        .as_ref()
                        .context("missing server policy")?
                        .retries;
                    row["restart_policy"] = if web && limit > 0 {
                        json!(format!("on-failure:{limit}"))
                    } else {
                        json!("no")
                    };
                    row["health"] = json!(health(&i, &p)?);
                }
                if logs {
                    let evidence = if p.events.contains_key("launcher") {
                        host::logs(&i, &p.manager()?)?
                    } else {
                        json!({"lines":[],"coverage":"missing"})
                    };
                    row["lines"] = evidence["lines"].clone();
                    row["coverage"] = evidence["coverage"].clone();
                }
                rows.push(row);
            }
        }
        Ok(
            json!({"outcome":"ok","project":name,"phase":run.map_or("down",|r|&r.phase),
            "generation":run.map(|r|&r.generation),"revision":run.map(|r|&r.revision),"items":rows}),
        )
    }
    fn receipt(
        &self,
        name: &str,
        key: &str,
        action: &str,
        settings: &str,
    ) -> Result<Option<Value>> {
        let sql =
            "SELECT action,generation,outcome,settings FROM compose_receipts WHERE project=? AND request=?";
        Ok(self.db.query_row(sql,[name,key],|r|{
            let original:String=r.get(0)?;
            if action!=original || settings!=r.get::<_,String>(3)?{return Ok(conflict("request key already used"))}
            let generation:Option<String>=r.get(1)?;
            let outcome:String=r.get(2)?;
            Ok(json!({"outcome":outcome,"project":name,"generation":generation,"action":action,"request":key}))
        }).optional()?)
    }
    pub fn compose(&self, project: Value, action: ComposeAction) -> Result<Value> {
        let settings = api::settings(&project);
        let serialized = serde_json::to_string(&settings)?;
        let servers = settings.is_some();
        let name = if servers { "servers" } else { "counter" };
        if !servers && project != api::counter() {
            return Ok(json!({"outcome":"rejected","reason":"unreviewed Compose model"}));
        }
        let run = self.latest(Some(name))?;
        let (op, key) = match action {
            ComposeAction::Ps {} => return self.project_view(name, run.as_ref(), false, None),
            ComposeAction::Logs { service } => {
                if service
                    .as_ref()
                    .is_some_and(|n| project["services"].get(n).is_none())
                {
                    return Ok(json!({"outcome":"rejected","reason":"unknown service"}));
                }
                return self.project_view(name, run.as_ref(), true, service.as_deref());
            }
            ComposeAction::Up { request } => ("up", request),
            ComposeAction::Down { request } => ("down", request),
            _ => {
                return Ok(json!({"outcome":"rejected","reason":"lifecycle requires OCI Compose"}))
            }
        };
        if key.is_empty()
            || key.len() > 64
            || !key
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"-_".contains(&b))
        {
            return Ok(json!({"outcome":"rejected","reason":"invalid request key"}));
        }
        if let Some(receipt) = self.receipt(name, &key, op, &serialized)? {
            return Ok(receipt);
        }
        if run
            .as_ref()
            .is_some_and(|r| r.phase != "down" && r.settings != settings)
        {
            return Ok(conflict(
                "active settings differ, use the original project to run down first",
            ));
        }
        let phase = run.as_ref().map_or("down", |r| r.phase.as_str());
        let mut generation = run.as_ref().map(|r| r.generation.clone());
        let mut lease = None;
        let tx = self.db.unchecked_transaction()?;
        let status = match (op, phase) {
            ("down", "down") => "ok",
            ("up", "running") => {
                let r = run.as_ref().unwrap();
                for web in [false, true] {
                    let (i, p) = self.owned(r, web)?;
                    if p.phase != "running" || p.stop || self.network.lost(&i) {
                        return Ok(conflict("project requires down"));
                    }
                }
                "ok"
            }
            ("up", "down") => {
                if !self.project_down()? || !self.active()?.is_empty() {
                    return Ok(conflict("another workload is active"));
                }
                if if servers {
                    store::cached("nginx")?.is_none() || store::cached("redis")?.is_none()
                } else {
                    store::cached("alpine")?.is_none()
                } {
                    return Ok(
                        json!({"outcome":"rejected","reason":"pull all pinned project images first"}),
                    );
                }
                let mut i = if servers {
                    Intent::new("redis", network::REDIS, None)?
                } else {
                    Intent::new("counter-db", network::DB, None)?
                };
                i.setting = settings.as_ref().map(|s| s.cache.clone());
                lease = match self.network.reserve(&mut i) {
                    Ok(l) => l,
                    Err(_) => return Ok(conflict("network or loopback port unavailable")),
                };
                let id = if servers {
                    String::new()
                } else {
                    let v = match volume::lookup(self, DATA)? {
                        Some(v) if run.as_ref().is_some_and(|r| r.volume == v.id) => v,
                        Some(_) => return Ok(conflict("foreign counter_data volume")),
                        None => {
                            let result = volume::create(self, DATA)?;
                            if result["outcome"] != "ok" {
                                return Ok(result);
                            }
                            volume::lookup(self, DATA)?.context("missing new volume")?
                        }
                    };
                    let id = v.id.clone();
                    i.storage = Some(storage::Attachment::counter(v)?);
                    id
                };
                i.config_digest = digest(i.config());
                queue(&tx, &i)?;
                let gen = uuid()?;
                let revision = digest(serde_json::to_vec(&(
                    project,
                    &i.fixture,
                    digest(TEMPLATE),
                ))?);
                tx.execute(
                    "INSERT INTO compose_runs VALUES(?,?,?,?,NULL,'starting-db',?,?,0,?)",
                    params![
                        gen,
                        revision,
                        id,
                        i.id,
                        now_ms()? + 12_000,
                        name,
                        serialized
                    ],
                )?;
                generation = Some(gen);
                "pending"
            }
            ("down", "running" | "failed" | "retrying" | "starting-web" | "starting-db") => {
                tx.execute("UPDATE compose_receipts SET outcome='failed' WHERE generation=? AND outcome='pending'",[&generation])?;
                tx.execute(
                    "UPDATE compose_runs SET phase='stopping' WHERE generation=?",
                    [&generation],
                )?;
                "pending"
            }
            ("up", "failed") => return Ok(conflict("project requires down")),
            _ => return Ok(conflict("another project operation is in progress")),
        };
        tx.execute(
            "INSERT INTO compose_receipts VALUES(?,?,?,?,?,?)",
            params![key, name, op, generation, status, serialized],
        )?;
        tx.commit()?;
        self.network.commit(lease);
        self.receipt(name, &key, op, &serialized)?
            .context("missing project receipt")
    }

    fn transition(&self, r: &Run, phase: &str) -> Result<()> {
        let tx = self.db.unchecked_transaction()?;
        ensure!(
            tx.execute(
                "UPDATE compose_runs SET phase=? WHERE generation=? AND phase=?",
                params![phase, r.generation, r.phase]
            )? == 1
        );
        let result = if phase == "failed" { "failed" } else { "ok" };
        tx.execute(
            "UPDATE compose_receipts SET outcome=? WHERE generation=? AND outcome='pending'",
            params![result, r.generation],
        )?;
        tx.commit()?;
        Ok(())
    }

    fn start_front(&self, r: &Run, retry: bool) -> Result<()> {
        let servers = r.project == "servers";
        let mut front = if servers {
            Intent::new("nginx", network::NGINX, None)?
        } else {
            Intent::new("counter-web", network::FRONT, None)?
        };
        front.setting = r.settings.as_ref().map(|s| s.site.clone());
        if self.network.reserve(&mut front).is_err() {
            return self.transition(r, "failed");
        }
        ensure!(front.network.as_ref() == Some(&r.db));
        front.config_digest = digest(front.config());
        let tx = self.db.unchecked_transaction()?;
        queue(&tx, &front)?;
        let sql="UPDATE compose_runs SET web=?,phase='starting-web',retries=retries+? WHERE generation=? AND web IS ? AND phase=?";
        ensure!(tx.execute(sql, params![front.id, retry, r.generation, r.web, r.phase])? == 1);
        tx.commit()?;
        Ok(())
    }

    pub(super) fn project_tick(&self) -> Result<()> {
        if hub::policy().is_some() {
            return self.oci_tick();
        }
        let Some(r) = self.latest(None)? else {
            return Ok(());
        };
        match r.phase.as_str() {
            "down" | "failed" => return Ok(()),
            "stopping" => {
                for web in [true, false] {
                    if web && r.web.is_none() {
                        continue;
                    }
                    let (i, mut p) = self.owned(&r, web)?;
                    if p.clean {
                        continue;
                    }
                    if matches!(p.phase.as_str(), "quarantine" | "interrupted" | "unknown") {
                        return self.transition(&r, "failed");
                    }
                    if p.result.is_some() {
                        if !p.remove {
                            p.remove = true;
                            self.save(&i, &p)?;
                        }
                    } else if !p.stop {
                        p.stop = true;
                        self.save(&i, &p)?;
                    }
                    return Ok(());
                }
                return self.transition(&r, "down");
            }
            "starting-db" | "starting-web" | "retrying" if now_ms()? >= r.deadline => {
                self.network.withdraw(&r.db);
                return self.transition(&r, "failed");
            }
            "starting-db" | "starting-web" | "retrying" | "running" => {}
            _ => anyhow::bail!("unknown project phase"),
        }
        for web in [false, true] {
            if web && r.web.is_none() {
                continue;
            }
            let (i, mut p) = self.owned(&r, web)?;
            if web
                && r.settings.as_ref().is_some_and(|s| r.retries < s.retries)
                && retryable(&p, r.retries)
            {
                if r.phase != "retrying" {
                    self.db.execute(
                        "UPDATE compose_runs SET phase='retrying',deadline=? WHERE generation=?",
                        params![now_ms()? + 12_000, r.generation],
                    )?;
                    return Ok(());
                }
                if !p.clean {
                    if !p.remove {
                        p.remove = true;
                        self.save(&i, &p)?;
                    }
                    return Ok(());
                }
                let (db, status) = self.owned(&r, false)?;
                if health(&db, &status)? != "healthy" {
                    return Ok(());
                }
                return self.start_front(&r, true);
            }
            if p.stop
                || p.result.is_some()
                || matches!(p.phase.as_str(), "quarantine" | "interrupted" | "unknown")
            {
                return self.transition(&r, "failed");
            }
            if p.phase != "running" {
                return Ok(());
            }
            if self.network.lost(&i) {
                return self.transition(&r, "failed");
            }
            if r.phase == "running" || (!web && r.web.is_some()) {
                continue;
            }
            let ready = if r.project == "servers" {
                health(&i, &p)? == "healthy"
            } else {
                let logs = host::logs(&i, &p.manager()?)?;
                let expected = if web { "web ready" } else { "db ready" };
                logs["lines"]
                    .as_array()
                    .context("missing logs")?
                    .iter()
                    .any(|line| line == expected)
            };
            if !ready {
                return Ok(());
            }
            if web {
                return self.transition(&r, "running");
            }
            return self.start_front(&r, false);
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn stale_or_failed_probes_cannot_admit_a_dependency() {
        let ok = json!(["skifflet-health 100 healthy 0"]);
        assert_eq!(observation(&ok, 100), "healthy");
        assert_eq!(observation(&ok, 99), "unknown");
        assert_eq!(observation(&ok, 3700), "unknown");
        assert_eq!(
            observation(
                &json!([
                    "skifflet-health 100 healthy 0",
                    "skifflet-health 200 unhealthy 2"
                ]),
                201
            ),
            "unhealthy"
        );
        assert_eq!(observation(&json!([]), 100), "starting");
    }
    #[test]
    fn restart_budget_requires_a_confirmed_main_failure() {
        let mut p = Progress {
            result: Some(json!({"kind":"exited","source":"main","code":1})),
            ..Default::default()
        };
        assert!(retryable(&p, 1));
        assert!(!retryable(&p, 2));
        p.stop = true;
        assert!(!retryable(&p, 0));
        p.stop = false;
        for (source, code) in [("main", 0), ("launcher", 1), ("init", 1)] {
            p.result = Some(json!({"kind":"exited","source":source,"code":code}));
            assert!(!retryable(&p, 0));
        }
    }

    #[test]
    fn reject_changed_models_before_mutation_and_preserve_receipts() -> Result<()> {
        let e = Engine {
            db: Connection::open_in_memory()?,
            network: Default::default(),
            boot: "test".into(),
        };
        e.db.execute_batch(SQL)?;
        e.init_projects()?;
        let mut altered = api::counter();
        altered["services"]["web"]["ports"][0]["host_ip"] = json!("0.0.0.0");
        let request = || ComposeAction::Down {
            request: "check".into(),
        };
        assert_eq!(e.compose(altered, request())?["outcome"], "rejected");
        assert!(e.receipt("counter", "check", "down", "null")?.is_none());
        let first = e.compose(api::counter(), request())?;
        assert_eq!(first["outcome"], "ok");
        assert_eq!(e.compose(api::counter(), request())?, first);
        assert_eq!(
            e.compose(
                api::counter(),
                ComposeAction::Up {
                    request: "check".into()
                }
            )?["outcome"],
            "conflict"
        );
        assert!(e.latest(None)?.is_none());
        Ok(())
    }
}
