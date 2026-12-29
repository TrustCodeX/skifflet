//! One controller owns the plan and the in-memory network reservations.
//! Never resume a held service without the original network generation.
use super::*;
use api::OciProject;

pub(super) const SCHEMA: &str = "
CREATE TABLE IF NOT EXISTS oci_volumes(id TEXT PRIMARY KEY,name TEXT UNIQUE NOT NULL,project TEXT NOT NULL,service TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS oci_projects(
 generation TEXT PRIMARY KEY, project TEXT NOT NULL, revision TEXT NOT NULL,
 network TEXT NOT NULL, phase TEXT NOT NULL, deadline INTEGER NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS single_active_project ON oci_projects((1)) WHERE phase!='down';
CREATE TABLE IF NOT EXISTS oci_members(
 generation TEXT NOT NULL REFERENCES oci_projects(generation),
 position INTEGER NOT NULL, service TEXT NOT NULL, image TEXT NOT NULL,
 invocation TEXT UNIQUE NOT NULL REFERENCES attempts(id),
 PRIMARY KEY(generation,position), UNIQUE(generation,service));";

struct Group {
    generation: String,
    revision: String,
    network: String,
    phase: String,
    deadline: i64,
}
struct Member {
    name: String,
    image: String,
    intent: Intent,
    progress: Progress,
}
impl Member {
    fn running(&self, engine: &Engine) -> bool {
        self.progress.phase == "running"
            && !self.progress.stop
            && !engine.network.lost(&self.intent)
    }
}

fn prepare(model: &OciProject) -> Result<Vec<Intent>> {
    ensure!(fs2_available()? > 1 << 30, "low disk space");
    let mut jobs = vec![];
    for job in &model.jobs {
        let entry = hub::by_source(&job.image).context("missing pinned image")?;
        let key = &entry.key;
        ensure!(job
            .image
            .ends_with(&format!("@{}", profile::revision(key)?)));
        let process = store::process(key, &job.command, false, &job.options)?;
        let root = store::location(key)?.join("rootfs/etc");
        ensure!(
            root.symlink_metadata()?.is_dir()
                && root
                    .join("resolv.conf")
                    .symlink_metadata()
                    .is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound),
            "private resolver unavailable"
        );
        if job.writable || job.volume.is_some() {
            let target = root
                .parent()
                .unwrap()
                .join(if job.writable { "work" } else { "data" });
            ensure!(
                target
                    .symlink_metadata()
                    .is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound),
                "reserved storage target"
            );
        }
        let mut intent = Intent::new(key, key, None)?;
        intent.process = Some(process);
        intent.options = job.options.clone();
        jobs.push(intent);
    }
    Ok(jobs)
}

impl Engine {
    fn group(&self, name: Option<&str>) -> Result<Option<Group>> {
        Ok(self.db.query_row("SELECT generation,revision,network,phase,deadline FROM oci_projects WHERE (?1 IS NULL OR project=?1) ORDER BY rowid DESC LIMIT 1",[name],|row|Ok(Group{
            generation:row.get(0)?,revision:row.get(1)?,network:row.get(2)?,phase:row.get(3)?,deadline:row.get(4)?
        })).optional()?)
    }
    pub fn oci_down(&self) -> Result<bool> {
        Ok(self.group(None)?.is_none_or(|g| g.phase == "down"))
    }
    fn members(&self, g: &Group) -> Result<Vec<Member>> {
        let mut query = self.db.prepare(
            "SELECT service,image,invocation FROM oci_members WHERE generation=? ORDER BY position",
        )?;
        let mut rows = query.query([&g.generation])?;
        let mut members = vec![];
        while let Some(row) = rows.next()? {
            let (intent, progress) = self
                .load(&row.get::<_, String>(2)?)?
                .context("missing project member")?;
            let name: String = row.get(0)?;
            let image: String = row.get(1)?;
            ensure!(
                intent.options.name.as_ref() == Some(&name)
                    && intent.network.as_ref() == Some(&g.generation)
                    && image.ends_with(&format!("@{}", intent.revision)),
                "member identity mismatch"
            );
            members.push(Member {
                name,
                image,
                intent,
                progress,
            });
        }
        ensure!((1..=2).contains(&members.len()) && members[0].intent.id == g.generation);
        Ok(members)
    }
    fn oci_view(
        &self,
        name: &str,
        group: Option<&Group>,
        logs: bool,
        filter: Option<&str>,
    ) -> Result<Value> {
        let mut items = vec![];
        if let Some(g) = group.filter(|g| g.phase != "down") {
            for m in self.members(g)? {
                if filter.is_some_and(|label| label != m.name) || m.progress.clean {
                    continue;
                }
                let p = m.progress;
                let i = m.intent;
                let mut view = p.view(&i);
                self.network.inspect(&i, &mut view);
                let mut row = json!({"service":m.name,"image":m.image,"phase":p.phase,"instance":view["instance"],
                    "storage":i.storage.as_ref().map(storage::Attachment::view),"invocation":i.id,"network":g.network,"address":view["network"]["address"],
                    "published":view["network"]["published"],"requested":i.options.publish,"exit":view["result"]["code"]});
                if logs {
                    let evidence = if p.events.contains_key("launcher") {
                        host::logs(&i, &p.manager()?)?
                    } else {
                        json!({"lines":[],"coverage":"missing"})
                    };
                    let mut lines = evidence["lines"].as_array().context("log array")?.clone();
                    while serde_json::to_vec(&lines)?.len() > 24000 {
                        lines.remove(0);
                    }
                    row["truncated"] =
                        json!(Some(lines.len()) != evidence["lines"].as_array().map(Vec::len));
                    row["lines"] = json!(lines);
                    row["coverage"] = evidence["coverage"].clone();
                }
                items.push(row);
            }
        }
        Ok(
            json!({"outcome":"ok","project":name,"phase":group.map_or("down",|g|&g.phase),
            "generation":group.map(|g|&g.generation),"revision":group.map(|g|&g.revision),"items":items}),
        )
    }

    pub fn oci_compose(&self, project: Value, action: ComposeAction) -> Result<Value> {
        let reject = |reason: &str| json!({"outcome":"rejected","reason":reason});
        if !lan::offline()
            || !hub::policy().is_some_and(|p| p.allow_oci_compose && p.allow_private_network)
        {
            return Ok(reject(
                "OCI Compose requires an authorized offline controller",
            ));
        }
        let model = match OciProject::parse(&project) {
            Ok(m) => m,
            Err(e) => return Ok(reject(&e.to_string())),
        };
        if model.stateful() && !hub::policy().is_some_and(|p| p.allow_stateful_compose) {
            return Ok(reject("stateful Compose requires operator permission"));
        }
        if model
            .jobs
            .iter()
            .any(|j| j.probe.is_some() || j.retries > 0)
        {
            return Ok(reject("stateful execution unavailable"));
        }
        let revision = digest(serde_json::to_vec(&project)?);
        let name = &model.name;
        let group = self.group(Some(name))?;
        let active = group.as_ref().filter(|g| g.phase != "down");
        let (op, key) = match action {
            ComposeAction::Ps {} => return self.oci_view(name, group.as_ref(), false, None),
            ComposeAction::Logs { service } => {
                if service
                    .as_ref()
                    .is_some_and(|s| !model.jobs.iter().any(|j| &j.name == s))
                {
                    return Ok(reject("unknown service"));
                }
                return self.oci_view(name, group.as_ref(), true, service.as_deref());
            }
            ComposeAction::Up { request } => ("up", request),
            ComposeAction::Down { request } => ("down", request),
        };
        if key.is_empty()
            || key.len() > 64
            || !key
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"-_".contains(&b))
        {
            return Ok(reject("invalid request key"));
        }
        if let Some(receipt) = self.receipt(name, &key, op, &revision)? {
            return Ok(receipt);
        }
        if active.is_some_and(|g| g.revision != revision) {
            return Ok(conflict("active revision differs"));
        }
        let mut generation = group.as_ref().map(|g| g.generation.clone());
        let mut plan = None;
        let status = match (op, active) {
            ("up", None) => {
                if !self.project_down()? || !self.active()?.is_empty() {
                    return Ok(conflict("another workload is active"));
                }
                let Ok(mut intents) = prepare(&model) else {
                    return Ok(reject("image, command, resolver or policy unavailable"));
                };
                // Reserve every endpoint, including a deferred publisher. On
                // error the temporary LAN drops without touching live state.
                let mut leases = lan::Lan::default();
                for i in &mut intents {
                    let Ok(m) = leases.reserve(i) else {
                        return Ok(conflict("network or port unavailable"));
                    };
                    leases.commit(m);
                }
                for (job, i) in model.jobs.iter().zip(&mut intents) {
                    if let Some(label) = &job.volume {
                        let Ok(v) = volume::for_service(self, name, &job.name, label) else {
                            return Ok(reject("volume unavailable or foreign"));
                        };
                        i.storage = Some(storage::Attachment::application(Some(v)));
                    } else if job.writable {
                        i.storage = Some(storage::Attachment::application(None));
                    }
                    i.config_digest = digest(i.config());
                }
                generation = Some(intents[0].id.clone());
                plan = Some((leases, intents));
                "pending"
            }
            ("up", Some(g))
                if g.phase == "running" && self.members(g)?.iter().all(|m| m.running(self)) =>
            {
                "ok"
            }
            ("up", Some(g)) if g.phase == "starting" => "pending",
            ("up", _) => return Ok(conflict("project requires down")),
            ("down", None) => "ok",
            ("down", Some(_)) => "pending",
            _ => unreachable!(),
        };
        let tx = self.db.unchecked_transaction()?;
        if let Some((_, intents)) = &plan {
            tx.execute(
                "INSERT INTO oci_projects VALUES(?,?,?,?,'starting',?)",
                params![generation, name, revision, model.network, now_ms()? + 15000],
            )?;
            for (position, (job, i)) in model.jobs.iter().zip(intents).enumerate() {
                let p = Progress {
                    phase: "held".into(),
                    ..Default::default()
                };
                tx.execute(
                    "INSERT INTO attempts(id,name,intent,progress) VALUES(?,?,?,?)",
                    params![
                        i.id,
                        i.workload,
                        serde_json::to_string(i)?,
                        serde_json::to_string(&p)?
                    ],
                )?;
                tx.execute(
                    "INSERT INTO oci_members VALUES(?,?,?,?,?)",
                    params![generation, position, job.name, job.image, i.id],
                )?;
            }
        } else if op == "down" && active.is_some() {
            tx.execute(
                "UPDATE oci_projects SET phase='stopping' WHERE generation=?",
                [&generation],
            )?;
            tx.execute("UPDATE compose_receipts SET outcome='failed' WHERE generation=? AND action='up' AND outcome='pending'",[&generation])?;
        }
        tx.execute(
            "INSERT INTO compose_receipts VALUES(?,?,?,?,?,?)",
            params![key, name, op, generation, status, revision],
        )?;
        tx.commit()?;
        if let Some((leases, _)) = plan {
            self.network.install_project(leases);
        }
        Ok(
            json!({"outcome":status,"project":name,"generation":generation,"action":op,"request":key}),
        )
    }

    fn advance(&self, g: &Group, phase: &str) -> Result<()> {
        let tx = self.db.unchecked_transaction()?;
        ensure!(
            tx.execute(
                "UPDATE oci_projects SET phase=? WHERE generation=? AND phase=?",
                params![phase, g.generation, g.phase]
            )? == 1
        );
        let outcome = if matches!(phase, "running" | "down") {
            "ok"
        } else {
            "failed"
        };
        tx.execute(
            "UPDATE compose_receipts SET outcome=? WHERE generation=? AND outcome='pending'",
            params![outcome, g.generation],
        )?;
        tx.commit()?;
        Ok(())
    }

    pub(super) fn oci_tick(&self) -> Result<()> {
        let Some(g) = self
            .group(None)?
            .filter(|g| !matches!(g.phase.as_str(), "down" | "failed"))
        else {
            return Ok(());
        };
        let members = self.members(&g)?;
        if matches!(g.phase.as_str(), "stopping" | "aborting") {
            for m in members.into_iter().rev() {
                let (i, mut p) = (m.intent, m.progress);
                if p.clean {
                    continue;
                }
                if matches!(p.phase.as_str(), "unknown" | "quarantine" | "interrupted") {
                    self.network.withdraw(&i.id);
                    return self.advance(&g, "failed");
                }
                if p.phase == "held" {
                    self.network.withdraw(&i.id);
                    p.clean = true;
                    p.phase = "exited".into();
                    p.result = Some(json!({"source":"controller","kind":"cancelled"}));
                } else if p.result.is_some() {
                    if p.remove {
                        return Ok(());
                    }
                    p.remove = true;
                } else {
                    if p.stop {
                        return Ok(());
                    }
                    p.stop = true;
                }
                return self.save(&i, &p);
            }
            return self.advance(
                &g,
                if g.phase == "stopping" {
                    "down"
                } else {
                    "failed"
                },
            );
        }
        ensure!(matches!(g.phase.as_str(), "starting" | "running"));
        if (g.phase == "starting" && now_ms()? >= g.deadline)
            || members.iter().any(|m| {
                let p = &m.progress;
                p.result.is_some()
                    || p.stop
                    || !self.network.reserved(&m.intent)
                    || matches!(p.phase.as_str(), "unknown" | "quarantine" | "interrupted")
                    || (p.phase == "running" && !m.running(self))
            })
        {
            for m in &members {
                self.network.withdraw(&m.intent.id);
            }
            return self.advance(&g, "aborting");
        }
        for m in members {
            if !m.running(self) {
                if m.progress.phase == "held" {
                    let mut p = m.progress;
                    p.phase = "requested".into();
                    self.save(&m.intent, &p)?;
                }
                return Ok(());
            }
        }
        if g.phase == "starting" {
            self.advance(&g, "running")?
        }
        Ok(())
    }
}
