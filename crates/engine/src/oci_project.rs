//! One controller owns the plan and the in-memory network reservations.
//! Never resume a held service without the original network generation.
use super::*;
use api::OciProject;
#[path = "catalog.rs"]
mod catalog;
#[path = "changes.rs"]
mod changes;
#[path = "control.rs"]
mod control;
#[path = "inventory.rs"]
mod inventory;
#[path = "jobs.rs"]
mod jobs;
#[path = "site_boot.rs"]
mod site_boot;

pub(super) const SCHEMA: &str = "
CREATE TABLE IF NOT EXISTS oci_volumes(id TEXT PRIMARY KEY,name TEXT UNIQUE NOT NULL,project TEXT NOT NULL,service TEXT NOT NULL,target TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS oci_projects(
 generation TEXT PRIMARY KEY, project TEXT NOT NULL, revision TEXT NOT NULL,
 network TEXT NOT NULL, phase TEXT NOT NULL, deadline INTEGER NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS active_project_name ON oci_projects(project) WHERE phase!='down';
CREATE TABLE IF NOT EXISTS oci_members(
 generation TEXT NOT NULL REFERENCES oci_projects(generation),
 position INTEGER NOT NULL, service TEXT NOT NULL, image TEXT NOT NULL,
 dependencies TEXT NOT NULL,budget INTEGER NOT NULL,restarts INTEGER NOT NULL,
 invocation TEXT UNIQUE NOT NULL REFERENCES attempts(id),
 PRIMARY KEY(generation,position), UNIQUE(generation,service));
CREATE TABLE IF NOT EXISTS oci_models(revision TEXT PRIMARY KEY, model TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS oci_changes(
 generation TEXT NOT NULL REFERENCES oci_projects(generation),request TEXT NOT NULL,
 position INTEGER NOT NULL,service TEXT NOT NULL,owner TEXT NOT NULL,
 target TEXT NOT NULL REFERENCES oci_models(revision),kind TEXT NOT NULL,
 phase TEXT NOT NULL,candidate TEXT NOT NULL,
 PRIMARY KEY(generation,request,service));";

impl Intent {
    // Compose ownership is independent of the standalone service flag.
    pub(crate) fn managed_compose(&self) -> bool {
        delegation::policy().is_some()
            && hub::managed()
            && self.workload.starts_with("compose-")
            && self.process.as_ref().is_some_and(|p| p.recipe.is_some())
    }
}

struct Group {
    generation: String,
    revision: String,
    network: String,
    phase: String,
    deadline: i64,
}
struct Member {
    halted: bool,
    name: String,
    image: String,
    intent: Intent,
    progress: Progress,
    dependencies: std::collections::BTreeMap<String, String>,
    budget: u8,
    restarts: u8,
}
#[cfg(test)]
fn observation_tag(tag: &str, now: i64) -> &'static str {
    observe(tag, now, 3500)
}
fn observe(tag: &str, now: i64, limit: i64) -> &'static str {
    let Some((state, time)) = tag.trim_end().split_at_checked(3) else {
        return "unknown";
    };
    let Ok(stamp) = i64::from_str_radix(time, 16) else {
        return "unknown";
    };
    if stamp < 0 || stamp > now || now - stamp > limit {
        return "unknown";
    }
    match state {
        "sfH" => "healthy",
        "sfD" => "degraded",
        "sfU" => "unhealthy",
        _ => "unknown",
    }
}
impl Member {
    fn health(&self, engine: &Engine) -> &'static str {
        if self.intent.probe.is_none() {
            return "none";
        }
        if !self.running(engine) {
            return "unknown";
        }
        self.observed().unwrap_or("unknown")
    }
    fn observed(&self) -> Result<&'static str> {
        let child = fields(
            self.progress
                .events
                .get("created")
                .context("missing process identity")?,
        )?;
        host::live(&self.intent, &child, false)?;
        let tag = fs::read_to_string(format!("/proc/{}/comm", child["pid"]))?;
        host::live(&self.intent, &child, false)?;
        let h = self.intent.probe.as_ref().context("missing probe")?;
        Ok(observe(
            &tag,
            now_ms()?,
            1000 * i64::from(h.interval + h.timeout) + 1500,
        ))
    }

    fn blockers<'a>(&'a self, engine: &Engine, members: &[Member]) -> Vec<&'a str> {
        self.dependencies
            .iter()
            .filter_map(|(key, condition)| {
                let met = members.iter().any(|provider| {
                    provider.name == *key
                        && match condition.as_str() {
                            "service_started" => provider.running(engine),
                            "service_healthy" => provider.health(engine) == "healthy",
                            "service_completed_successfully" => completed(provider, members),
                            _ => false,
                        }
                });
                (!met).then_some(key.as_str())
            })
            .collect()
    }

    fn running(&self, engine: &Engine) -> bool {
        self.progress.phase == "running"
            && !self.progress.stop
            && !engine.network.lost(&self.intent)
    }
}

fn completed(m: &Member, members: &[Member]) -> bool {
    !m.progress.stop
        && m.progress
            .result
            .as_ref()
            .is_some_and(|v| v["source"] == "main" && v["kind"] == "exited" && v["code"] == 0)
        && members.iter().any(|consumer| {
            consumer
                .dependencies
                .get(&m.name)
                .is_some_and(|cond| cond == "service_completed_successfully")
        })
}

fn transition_conflict(phase: &str, op: &str) -> Option<&'static str> {
    match phase {
        "recovery" => Some("boot changed, operator review required"),
        // A supervisor can stop a member before the owner's ExecStop requests down.
        // Both phases drain the same generation. Record down through the usual
        // revision check and transaction, then wait for cleanup before reporting ok.
        "aborting" if op == "down" => None,
        "updating" | "pausing" | "stopping" | "aborting" => Some("project operation in progress"),
        _ => None,
    }
}

fn snapshot_budget(available: u64, copies: usize) -> bool {
    copies <= 6 && available > (1 << 30) + copies as u64 * (384 << 20)
}

fn prepare(
    model: &OciProject,
    grant: &hub::Grant,
    revision: &str,
) -> Result<Vec<(Intent, Option<mounts::Secret>)>> {
    let copies = model.jobs.iter().filter(|j| j.writable).count();
    ensure!(snapshot_budget(fs2_available()?, copies), "snapshot budget");
    if model
        .jobs
        .iter()
        .any(|j| j.writable || !j.mounts.is_empty())
    {
        mounts::supported(Path::new(BASE))?;
    }
    let mut jobs = vec![];
    for job in &model.jobs {
        ensure!(
            job.links.ports.is_empty() || hub::policy().is_some_and(|p| p.allow_loopback_publish),
            "publication denied"
        );
        let entry = hub::by_source(&job.image).context("missing pinned image")?;
        let key = &entry.key;
        ensure!(job
            .image
            .ends_with(&format!("@{}", profile::revision(key)?)));
        let process = store::service_process(
            key,
            &job.command,
            false,
            &job.options,
            Some(&oci::Recipe {
                container: uuid()?,
                created: std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)?
                    .as_secs(),
                links: job.links.clone(),
                revision: revision.into(),
                epoch: hub::epoch().context("policy unavailable")?.into(),
                uid: job.uid,
                inherit_probe: job.inherit_probe,
                user: job.user.clone(),
                entrypoint: job.entrypoint.clone(),
                clear_command: job.clear_command,
            }),
        )?;
        let root = store::location(key)?.join("rootfs/etc");
        ensure!(
            root.symlink_metadata()?.is_dir()
                && root
                    .join("resolv.conf")
                    .symlink_metadata()
                    .is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound),
            "private resolver unavailable"
        );
        let root = root.parent().unwrap();
        if job.output {
            ensure!(
                Some(mounts::output_identity(job.uid)?) == grant.output,
                "output not authorized"
            );
        }
        for target in job.mounts.keys() {
            let source = root.join(&target[1..]);
            match source.symlink_metadata() {
                Ok(m) => {
                    ensure!(m.is_dir());
                    if !job.nocopy.contains(target) {
                        volume::check_seed(&source)?;
                    }
                }
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => (),
                Err(e) => return Err(e.into()),
            }
        }
        for target in job
            .writable
            .then_some("work")
            .into_iter()
            .chain(job.writable.then_some("state"))
            .chain(job.output.then_some("export"))
            .chain(job.tmpfs.then_some("scratch"))
            .chain(job.bind.then_some("input"))
        {
            ensure!(
                root.join(target)
                    .symlink_metadata()
                    .is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound),
                "reserved mount target"
            );
        }
        let mut intent = Intent::new(
            &format!("compose-{}-{}-{}", model.name.len(), model.name, job.name),
            key,
            None,
        )?;
        if job.probe.is_some() || process.image_probe.is_some() || process.scratch_volume.is_some()
        {
            ensure!(
                root.join("skifflet-init")
                    .symlink_metadata()
                    .is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound),
                "reserved health supervisor"
            );
        }
        intent.probe = job.probe.clone().or_else(|| process.image_probe.clone());
        intent.process = Some(process);
        intent.options = job.options.clone();
        let secret = job
            .secret
            .as_ref()
            .map(|s| {
                let version = grant.secrets.get(s).context("missing credential grant")?;
                ensure!(
                    !job.file_secret || version == "one",
                    "file secret version mismatch"
                );
                mounts::Secret::preflight(root, s, version, job.uid)
            })
            .transpose()?;
        jobs.push((intent, secret));
    }
    for j in &model.jobs {
        for (provider, condition) in &j.dependencies {
            if condition == "service_healthy" {
                ensure!(
                    model
                        .jobs
                        .iter()
                        .zip(&jobs)
                        .any(|(job, (i, _))| job.name == *provider && i.probe.is_some()),
                    "provider has no healthcheck"
                );
            }
        }
    }
    Ok(jobs)
}

impl Engine {
    fn group(&self, name: Option<&str>) -> Result<Option<Group>> {
        Ok(self.db.query_row("SELECT generation,revision,network,phase,deadline FROM oci_projects WHERE (?1 IS NULL OR project=?1) ORDER BY rowid DESC LIMIT 1",[name],|row|Ok(Group{
            generation:row.get(0)?,revision:row.get(1)?,network:row.get(2)?,phase:row.get(3)?,deadline:row.get(4)?
        })).optional()?)
    }
    // A stopped container still has a root and can be resumed. A planned
    // replacement may not have an attempt yet. Both pin their verified image.
    pub fn references_image(&self, revision: &str) -> Result<bool> {
        if self.image_in_use(revision)? {
            return Ok(true);
        }
        Ok(self.db.query_row(
            "SELECT EXISTS(
                SELECT 1 FROM oci_projects p JOIN oci_members m USING(generation)
                JOIN attempts a ON m.invocation=a.id
                WHERE p.phase!='down' AND json_extract(a.intent,'$.revision')=?1
                UNION ALL
                SELECT 1 FROM oci_changes c JOIN oci_projects p USING(generation)
                WHERE p.phase='updating' AND c.phase IN ('planned','stopping','starting')
                AND json_extract(c.candidate,'$.revision')=?1)",
            [revision],
            |row| row.get(0),
        )?)
    }

    pub fn oci_down(&self) -> Result<bool> {
        Ok(self.db.query_row(
            "SELECT NOT EXISTS(SELECT 1 FROM oci_projects WHERE phase!='down')",
            [],
            |r| r.get(0),
        )?)
    }
    fn members(&self, g: &Group) -> Result<Vec<Member>> {
        let mut query = self.db.prepare(
            "SELECT service,image,invocation,dependencies,budget,restarts FROM oci_members WHERE generation=? ORDER BY position",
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
            // A collected attempt is reusable only after an explicit member stop.
            let halted=progress.clean && self.db.query_row("SELECT EXISTS(SELECT 1 FROM oci_changes WHERE generation=? AND service=? AND owner=? AND kind='halt' AND phase='done')",params![g.generation,name,intent.id],|r|r.get::<_,bool>(0))?;
            members.push(Member {
                halted,
                name,
                image,
                intent,
                progress,
                dependencies: serde_json::from_str(&row.get::<_, String>(3)?)?,
                budget: row.get(4)?,
                restarts: row.get(5)?,
            });
        }
        ensure!((1..=6).contains(&members.len()));
        Ok(members)
    }
    fn project_id(session: &api::Session, name: &str) -> Result<String> {
        Ok(digest(serde_json::to_vec(&(
            &session.engine,
            &session.scope,
            name,
        ))?))
    }

    fn oci_view(
        &self,
        session: &api::Session,
        name: &str,
        group: Option<&Group>,
        logs: bool,
        filter: Option<&str>,
    ) -> Result<Value> {
        let project_id = Self::project_id(session, name)?;
        if let Some(g) = group.filter(|g| g.phase == "recovery_hold") {
            return Ok(
                json!({"outcome":"ok","project":name,"project_id":project_id,
                "generation":g.generation,"revision":g.revision,"phase":"recovery_hold",
                "reason_code":managed::reason(&self.db,&g.generation)?,"items":[]}),
            );
        }
        let items = if let Some(g) = group.filter(|g| g.phase != "down") {
            self.status_items(&project_id, g, &self.members(g)?, logs, filter)?
        } else {
            Vec::new()
        };
        Ok(
            json!({"outcome":"ok","project":name,"project_id":project_id,"phase":group.map_or("down",|g|&g.phase),
            "changes":self.change_view(group)?,"generation":group.map(|g|&g.generation),"revision":group.map(|g|&g.revision),"items":items}),
        )
    }

    fn status_items(
        &self,
        project_id: &str,
        g: &Group,
        members: &[Member],
        logs: bool,
        filter: Option<&str>,
    ) -> Result<Vec<Value>> {
        let mut items = vec![];
        for m in members {
            if filter.is_some_and(|label| label != m.name) || (m.progress.clean && logs) {
                continue;
            }
            let health = m.health(self);
            let p = &m.progress;
            let i = &m.intent;
            let mut view = p.view(i);
            self.network.inspect(i, &mut view);
            let blocked = if p.phase == "held" {
                m.blockers(self, members)
            } else {
                vec![]
            };
            let mut row = json!({"service":m.name,"dependencies":m.dependencies,"blocked_by":blocked,
                    "service_id":digest(serde_json::to_vec(&(&project_id,&m.name))?),
                    "service_revision":self.service_revision(m)?,
                    "container":view["container"],
                    "live_instance":m.running(self).then_some(&view["instance"]),
                    "health":health,"restarts":m.restarts,"max_restarts":m.budget,"image":m.image,"phase":p.phase,"instance":view["instance"],
                    "storage":view["storage"],"invocation":i.id,"network":g.network,"address":view["network"]["address"],
                    "attachments":view["network"]["attachments"],"publications":view["network"]["publications"],"published":view["network"]["published"],"requested":i.options.publish,"exit":view["result"]["code"]});
            if !logs {
                row["bindings"] = view["network"]["bindings"].clone();
            }
            if logs {
                let evidence = if p.events.contains_key("launcher") {
                    host::logs(i, &p.manager()?)?
                } else {
                    json!({"lines":[],"coverage":"missing"})
                };
                let mut lines = evidence["lines"].as_array().context("log array")?.clone();
                while serde_json::to_vec(&lines)?.len() > 7000 {
                    lines.remove(0);
                }
                row["truncated"] =
                    json!(Some(lines.len()) != evidence["lines"].as_array().map(Vec::len));
                row["lines"] = json!(lines);
                row["coverage"] = evidence["coverage"].clone();
            }
            items.push(row);
        }
        Ok(items)
    }

    pub fn oci_compose(
        &self,
        session: &api::Session,
        mut project: Value,
        action: ComposeAction,
    ) -> Result<Value> {
        let reject = |reason: &str| json!({"outcome":"rejected","reason":reason});
        if !lan::offline()
            || !hub::policy().is_some_and(|p| p.allow_oci_compose && p.allow_private_network)
        {
            return Ok(reject(
                "OCI Compose requires an authorized offline controller",
            ));
        }
        let epoch = project.as_object_mut().and_then(|p| p.remove("_policy"));
        if delegation::policy().is_some_and(|d| d.model(&project).is_err())
            || hub::hosted().is_some_and(|site| !site.admits(&project))
        {
            return Ok(reject("outside hosted site revision"));
        }
        let model = match OciProject::parse(&project) {
            Ok(m) => m,
            Err(e) => return Ok(reject(&e.to_string())),
        };
        if matches!(
            action,
            ComposeAction::Up { .. }
                | ComposeAction::Apply { .. }
                | ComposeAction::Restart { .. }
                | ComposeAction::Plan {}
        ) && (!hub::current() || epoch.as_ref().and_then(Value::as_str) != hub::epoch())
        {
            return Ok(reject("stale project policy"));
        }
        if model.extended() && !hub::policy().is_some_and(|p| p.allow_compose_mounts) {
            return Ok(reject("extended mounts unavailable"));
        }
        if model.stateful() && !hub::policy().is_some_and(|p| p.allow_stateful_compose) {
            return Ok(reject("stateful Compose requires operator permission"));
        }
        self.admitted_compose(session, project, model, action)
    }

    fn admitted_compose(
        &self,
        session: &api::Session,
        project: Value,
        mut model: OciProject,
        action: ComposeAction,
    ) -> Result<Value> {
        let reject = |reason: &str| json!({"outcome":"rejected","reason":reason});
        let revision = digest(serde_json::to_vec(&project)?);
        let name = &model.name;
        let group = self.group(Some(name))?;
        let active = group.as_ref().filter(|g| g.phase != "down");
        let mut selected = None;
        let mut expected = None;
        let (op, key) = match action {
            ComposeAction::Plan {} => {
                if let Some(g) = active {
                    return self.begin_changes(
                        g,
                        &project,
                        &mut model,
                        changes::Request {
                            op: "plan",
                            key: "",
                            target: &revision,
                            fingerprint: "",
                            selected: None,
                        },
                    );
                }
                let Some(grant) = hub::policy()
                    .and_then(|p| p.projects.get(&revision))
                    .or_else(delegation::grant)
                else {
                    return Ok(reject("project revision not granted"));
                };
                for job in &mut model.jobs {
                    let Some(uid) = grant.users.get(&job.name) else {
                        return Ok(reject("missing identity"));
                    };
                    job.uid = *uid;
                }
                if grant.users.len() != model.jobs.len()
                    || prepare(&model, grant, &revision).is_err()
                    || volume::preflight(self, &model).is_err()
                {
                    return Ok(reject("admission preflight failed"));
                }
                return Ok(
                    json!({"outcome":"ok","target_revision":revision,"reserved":false,"services":model.jobs.iter().map(|j|json!({"service":j.name,"action":"create","retained_volumes":j.mounts})).collect::<Vec<_>>() }),
                );
            }
            ComposeAction::Ps {} => {
                return self.oci_view(session, name, group.as_ref(), false, None)
            }
            ComposeAction::Logs { service } => {
                if service
                    .as_ref()
                    .is_some_and(|s| !model.jobs.iter().any(|j| &j.name == s))
                {
                    return Ok(reject("unknown service"));
                }
                return self.oci_view(session, name, group.as_ref(), true, service.as_deref());
            }
            ComposeAction::Up { request } => ("up", request),
            ComposeAction::Down { request } => ("down", request),
            ComposeAction::Stop { request } => ("stop", request),
            ComposeAction::Restart { request, service } => {
                selected = service;
                ("restart", request)
            }
            ComposeAction::Apply {
                request,
                generation,
                revision,
            } => {
                expected = Some((generation, revision));
                ("apply", request)
            }
        };
        if key.is_empty()
            || key.len() > 64
            || !key
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"-_".contains(&b))
        {
            return Ok(reject("invalid request key"));
        }
        if hub::managed() {
            if let Some(g) = active {
                if let Some(reply) = managed::gate(&g.phase, op) {
                    return Ok(reply);
                }
                if g.revision != revision {
                    return Ok(managed::conflict(
                        "revision_mismatch",
                        "expected matching revision",
                    ));
                }
            }
        }
        let fingerprint = if selected.is_some() || expected.is_some() {
            digest(serde_json::to_vec(&(&revision, &selected, &expected))?)
        } else {
            revision.clone()
        };
        if let Some(receipt) = self.receipt(name, &key, op, &fingerprint)? {
            if hub::managed() && receipt["outcome"] == "ok" && op == "down" && active.is_some() {
                return Ok(managed::conflict(
                    "stale_request",
                    "down receipt belongs to a previous generation",
                ));
            }
            return Ok(receipt);
        }
        if let Some((generation, prior)) = &expected {
            if !active.is_some_and(|g| &g.generation == generation && &g.revision == prior) {
                return Ok(conflict("stale generation or revision"));
            }
        }
        if let Some(g) = active {
            if op != "down" && g.phase == "running" {
                let current = self.members(g)?;
                if current.len()
                    != self.model(&g.revision)?["services"]
                        .as_object()
                        .context("services")?
                        .len()
                    || current.iter().any(|m| m.halted)
                {
                    return Ok(conflict(
                        "resume individually stopped members or run down before reconciliation",
                    ));
                }
            }
            if let Some(reason) = transition_conflict(&g.phase, op) {
                return Ok(managed::conflict("operation_in_progress", reason));
            }
            if op == "apply"
                || op == "restart"
                || (op == "up"
                    && matches!(g.phase.as_str(), "stopped" | "partial")
                    && g.revision == revision)
            {
                if op != "apply" && g.revision != revision {
                    return Ok(conflict("expected matching revision"));
                }
                return self.begin_changes(
                    g,
                    &project,
                    &mut model,
                    changes::Request {
                        op,
                        key: &key,
                        fingerprint: &fingerprint,
                        selected: selected.as_deref(),
                        target: &revision,
                    },
                );
            }
        }
        if active.is_some_and(|g| g.revision != revision) {
            return Ok(conflict(
                "active revision differs, use up --expect GENERATION REVISION",
            ));
        }
        let mut generation = group.as_ref().map(|g| g.generation.clone());
        let mut plan = None;
        let status = match (op, active) {
            ("up", None) => {
                let (count,reserved):(usize,usize)=self.db.query_row(
                "SELECT count(distinct p.generation), count(m.service) FROM oci_projects p LEFT JOIN oci_members m USING(generation) WHERE p.phase!='down'",[],|r|Ok((r.get(0)?,r.get(1)?)))?;
                if count >= delegation::policy().map_or(2, |d| d.max_workloads)
                    || reserved + model.jobs.len()
                        > delegation::policy().map_or(6, |d| d.max_workloads)
                {
                    return Ok(managed::conflict(
                        "capacity_exhausted",
                        "project or service capacity exhausted",
                    ));
                }
                if self.latest(None)?.is_some_and(|r| r.phase != "down") {
                    return Ok(conflict("legacy project is active"));
                }
                for id in self.active()? {
                    if !self.db.query_row("SELECT EXISTS(SELECT 1 FROM oci_members JOIN oci_projects USING(generation) WHERE invocation=? AND phase!='down')",[id],|r|r.get::<_,bool>(0))? {
                        return Ok(conflict("unrelated workload is active"));
                    }
                }
                let Some(grant) = hub::policy()
                    .and_then(|p| p.projects.get(&revision))
                    .or_else(delegation::grant)
                else {
                    return Ok(reject("project revision not granted"));
                };
                if grant.users.len() != model.jobs.len() {
                    return Ok(reject("identity grant mismatch"));
                }
                for job in &mut model.jobs {
                    let Some(uid) = grant.users.get(&job.name) else {
                        return Ok(reject("identity unavailable"));
                    };
                    job.uid = *uid;
                }
                if model.jobs.iter().any(|j|j.output)&&self.db.query_row("SELECT EXISTS(SELECT 1 FROM oci_members m JOIN oci_projects p USING(generation) JOIN attempts a ON m.invocation=a.id WHERE p.phase!='down' AND json_extract(a.intent,'$.mounts.output') IS NOT NULL)",[],|r|r.get::<_,bool>(0))? {
                    return Ok(conflict("output bind already reserved"));
                }
                let mut prepared = match prepare(&model, grant, &revision) {
                    Ok(v) => v,
                    Err(err) => {
                        eprintln!("project admission: {err:#}");
                        return Ok(reject("image, command, resolver or policy unavailable"));
                    }
                };
                // Reserve every endpoint, including a deferred publisher. On
                // error the temporary LAN drops without touching live state.
                let mut leases = lan::Lan::default();
                for (i, _) in &mut prepared {
                    let Ok(m) = leases.reserve(i) else {
                        return Ok(conflict("network or port unavailable"));
                    };
                    leases.commit(m);
                }
                let mounted = hub::policy().is_some_and(|p| p.allow_compose_mounts);
                if mounted && volume::preflight(self, &model).is_err() {
                    return Ok(reject("volume owner or capacity mismatch"));
                }
                let input = if model.jobs.iter().any(|j| j.bind) {
                    let Ok(pin) = mounts::Input::pin() else {
                        return Ok(reject("operator input unavailable"));
                    };
                    Some(pin)
                } else {
                    None
                };
                let mut intents = Vec::new();
                for (job, (mut i, secret)) in model.jobs.iter().zip(prepared) {
                    if mounted {
                        i.mounts = Some(mounts::Mounts::new(
                            self,
                            name,
                            job,
                            &i.id,
                            input.as_ref(),
                            secret,
                        )?);
                    } else if let Some(label) = &job.volume {
                        let Ok(v) = volume::for_service(self, name, &job.name, label) else {
                            return Ok(reject("volume unavailable or foreign"));
                        };
                        i.storage = Some(storage::Attachment::application(Some(v)));
                    } else if job.writable {
                        i.storage = Some(storage::Attachment::application(None));
                    }
                    i.config_digest = digest(i.config());
                    intents.push(i);
                }
                generation = Some(intents[0].id.clone());
                leases.project = generation.clone();
                plan = Some((leases, intents));
                "pending"
            }
            ("up", Some(g)) if g.phase == "running" && self.satisfied(g)? => "ok",
            ("up", Some(g)) if g.phase == "starting" => "pending",
            ("up", _) => return Ok(conflict("project requires down")),
            ("stop", Some(g)) if g.phase == "stopped" => "ok",
            ("stop", Some(g)) if g.phase == "running" => "pending",
            ("stop" | "restart" | "apply", _) => {
                return Ok(conflict("project state does not permit this action"))
            }
            ("down", None) => "ok",
            ("down", Some(_)) => "pending",
            _ => unreachable!(),
        };
        let tx = self.db.unchecked_transaction()?;
        if let Some((_, intents)) = &plan {
            tx.execute(
                "INSERT OR IGNORE INTO oci_models VALUES(?,?)",
                params![revision, serde_json::to_string(&project)?],
            )?;
            tx.execute(
                "INSERT INTO oci_projects VALUES(?,?,?,?,'starting',?)",
                params![generation, name, revision, model.network, now_ms()? + 30000],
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
                    "INSERT INTO oci_members VALUES(?,?,?,?,?,?,0,?)",
                    params![
                        generation,
                        position,
                        job.name,
                        job.image,
                        serde_json::to_string(&job.dependencies)?,
                        job.retries,
                        i.id
                    ],
                )?;
            }
        } else if op == "stop" && status == "pending" {
            ensure!(tx.execute("UPDATE oci_projects SET phase='pausing' WHERE generation=? AND phase='running'",[&generation])?==1);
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
        if hub::managed() && phase == "running" {
            let id: String = tx.query_row(
                "SELECT invocation FROM oci_members WHERE generation=? AND service='web'",
                [&g.generation],
                |r| r.get(0),
            )?;
            managed::ready(&tx, &g.generation, &id, &self.boot, now_ms()?)?;
        }
        let outcome = if matches!(phase, "running" | "down" | "stopped") {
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

    // The old invocation has been collected. Re-check image and command
    // admission before reserving a new endpoint for the same generation.
    fn replace_member(&self, g: &Group, m: &Member) -> Result<()> {
        let old = &m.intent;
        let mut next = Intent::new(&old.workload, &old.profile, old.storage.clone())?;
        ensure!(next.revision == old.revision && next.fixture == old.fixture);
        next.mounts = old.mounts.clone();
        if let Some(m) = &next.mounts {
            m.verify_sources()?;
        }
        next.options = old.options.clone();
        next.probe = old.probe.clone();
        let process = old.process.as_ref().context("missing process")?;
        next.process = Some(store::service_process(
            &old.profile,
            &process.replacement,
            false,
            &old.options,
            process.recipe.as_ref(),
        )?);
        ensure!(next.process == old.process);
        next.network = old.network.clone();
        let lease = self.network.reserve(&mut next)?;
        ensure!(next.network == old.network);
        next.config_digest = digest(next.config());
        let tx = self.db.unchecked_transaction()?;
        queue(&tx, &next)?;
        ensure!(tx.execute("UPDATE oci_members SET invocation=?,restarts=restarts+1 WHERE generation=? AND invocation=? AND restarts<budget",params![next.id,g.generation,old.id])?==1);
        ensure!(tx.execute("UPDATE oci_projects SET phase='starting',deadline=? WHERE generation=? AND phase IN ('starting','running')",params![now_ms()?+15000,g.generation])?==1);
        tx.commit()?;
        self.network.commit(lease);
        Ok(())
    }

    pub(super) fn oci_tick(&self) -> Result<()> {
        let mut query = self.db.prepare(
            "SELECT project FROM oci_projects WHERE phase NOT IN ('down','failed','partial','stopped','recovery','recovery_hold') ORDER BY rowid",
        )?;
        let projects = query
            .query_map([], |r| r.get::<_, String>(0))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        drop(query);
        for project in projects {
            let g = self
                .group(Some(&project))?
                .context("missing active group")?;
            let recovering = g.phase == "recovering";
            let generation = g.generation.clone();
            if let Err(error) = self.tick_group(g) {
                if recovering {
                    self.network.release_project(&generation);
                    managed::hold(&self.db, &generation, "reconciliation_error")?;
                }
                eprintln!("project {project} reconciliation paused: {error:#}");
            }
        }
        Ok(())
    }
    fn satisfied(&self, g: &Group) -> Result<bool> {
        let members = self.members(g)?;
        Ok(members
            .iter()
            .all(|m| m.running(self) || completed(m, &members)))
    }
    fn tick_group(&self, g: Group) -> Result<()> {
        let members = self.members(&g)?;
        if hub::managed() && g.phase == "stopping" {
            ensure!(members.len() == 1);
            let m = &members[0];
            match managed::teardown(
                host::absent(&m.intent)?,
                m.intent.boot != self.boot,
                m.progress.clean,
                &m.progress.phase,
            ) {
                managed::Teardown::Finish => {
                    self.network.release_project(&g.generation);
                    let mut p = self.load(&m.intent.id)?.context("attempt")?.1;
                    p.phase = "exited".into();
                    p.clean = true;
                    p.result
                        .get_or_insert(json!({"source":"controller","kind":"absent"}));
                    self.save(&m.intent, &p)?;
                    return self.advance(&g, "down");
                }
                managed::Teardown::Hold => {
                    return managed::hold(&self.db, &g.generation, "absence_unverified")
                }
                managed::Teardown::Drain => {}
            }
        }
        if g.phase == "updating" {
            return self.tick_changes(&g, &members);
        }
        if matches!(g.phase.as_str(), "stopping" | "aborting" | "pausing") {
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
            if g.phase == "pausing" {
                self.network.release_project(&g.generation);
                return self.advance(&g, "stopped");
            }
            for m in self.members(&g)? {
                if let Some(plan) = m.intent.mounts {
                    plan.retire()?;
                }
            }
            self.network.release_project(&g.generation);
            return self.advance(
                &g,
                if g.phase == "stopping" {
                    "down"
                } else {
                    "failed"
                },
            );
        }
        ensure!(matches!(
            g.phase.as_str(),
            "starting" | "running" | "recovering"
        ));
        // Controller-owned intentional stops must not trigger retry or project abort.
        let members: Vec<_> = members.into_iter().filter(|m| !m.halted).collect();
        let timed_out =
            matches!(g.phase.as_str(), "starting" | "recovering") && now_ms()? >= g.deadline;
        let owned = self.network.owns_project(&g.generation);
        let retry = |m: &Member| m.restarts < m.budget && retryable(&m.progress, m.restarts);
        if hub::managed() && matches!(g.phase.as_str(), "running" | "recovering") {
            ensure!(members.len() == 1);
            let m = &members[0];
            let p = &m.progress;
            if !timed_out
                && !p.stop
                && !p.route_lost
                && p.result.as_ref().is_some_and(managed::service_failure)
            {
                self.network.release_project(&g.generation);
                return managed::failed(&self.db, &g.generation, &m.intent.id, &self.boot);
            }
            if timed_out
                || !owned
                || p.result.is_some()
                || p.stop
                || !self.network.reserved(&m.intent)
                || matches!(p.phase.as_str(), "unknown" | "interrupted" | "quarantine")
            {
                self.network.release_project(&g.generation);
                return managed::hold(
                    &self.db,
                    &g.generation,
                    if timed_out {
                        "recovery_timeout"
                    } else {
                        "owner_unavailable"
                    },
                );
            }
            if m.running(self) {
                managed::stable(&self.db, &g.generation, &m.intent.id, &self.boot, now_ms()?)?;
            }
        }
        if timed_out
            || !owned
            || members.iter().any(|m| {
                let p = &m.progress;
                if p.result.is_some() {
                    return !completed(m, &members) && !retry(m);
                }
                p.stop
                    || !self.network.reserved(&m.intent)
                    || matches!(p.phase.as_str(), "unknown" | "quarantine" | "interrupted")
            })
        {
            for m in &members {
                self.network.withdraw(&m.intent.id);
            }
            return self.advance(&g, "aborting");
        }
        if let Some(m) = members.iter().find(|m| retry(m)) {
            if m.progress.clean {
                if let Err(error) = self.replace_member(&g, m) {
                    eprintln!("replacement unavailable: {error:#}");
                    return self.advance(&g, "aborting");
                }
            } else if !m.progress.remove {
                let mut p = self.load(&m.intent.id)?.context("missing attempt")?.1;
                p.remove = true;
                self.save(&m.intent, &p)?;
            }
            return Ok(());
        }
        let mut pending = false;
        for m in &members {
            if m.running(self) || completed(m, &members) {
                continue;
            }
            pending = true;
            if m.progress.phase == "held" && m.blockers(self, &members).is_empty() {
                let mut p = self.load(&m.intent.id)?.context("missing held attempt")?.1;
                p.phase = "requested".into();
                self.save(&m.intent, &p)?;
            }
        }
        if pending {
            return Ok(());
        }
        if matches!(g.phase.as_str(), "starting" | "recovering") {
            self.advance(&g, "running")?
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn down_during_abort_survives_only_after_cleanup() -> Result<()> {
        for finish in [false, true] {
            let db = Connection::open_in_memory()?;
            for schema in [SQL, PROJECT_SQL, SCHEMA] {
                db.execute_batch(schema)?;
            }
            crate::ledger::observe(&db, true, "first")?;
            let engine = Engine {
                db,
                network: Default::default(),
                boot: "first".into(),
            };
            let id = "1".repeat(32);
            let hash = "a".repeat(64);
            let project = json!({
                "name": "demo",
                "networks": {"default": {"name": "demo_default", "ipam": {}}},
                "services": {"web": {
                    "image": format!("demo/web@sha256:{hash}"),
                    "pull_policy": "never", "read_only": true, "networks": {"default": null}
                }}
            });
            let rev = digest(serde_json::to_vec(&project)?);
            engine.db.execute(
                "INSERT INTO oci_projects VALUES(?, 'demo', ?, 'demo_default', 'running', 0)",
                params![id, rev],
            )?;
            let mut intent: Intent = serde_json::from_value(json!({
                "id":id,"instance":id,"workload":"web","boot":"first","profile":format!("oci@sha256:{hash}"),
                "fixture":"","network":id,"config_digest":"","revision":format!("sha256:{hash}"),"schema":1
            }))?;
            intent.options.name = Some("web".into());
            intent.config_digest = digest(intent.config());
            let mut progress = Progress {
                phase: "exited".into(),
                result: Some(json!({"source":"main","kind":"exited","code":0})),
                ..Default::default()
            };
            engine.db.execute(
                "INSERT INTO attempts VALUES(?, 'web', ?, ?, 1)",
                params![
                    id,
                    serde_json::to_string(&intent)?,
                    serde_json::to_string(&progress)?
                ],
            )?;
            engine.db.execute(
                "INSERT INTO oci_members VALUES(?, 0, 'web', ?, '{}', 0, 0, ?)",
                params![id, project["services"]["web"]["image"].as_str(), id],
            )?;
            let phase = || -> Result<String> { Ok(engine.group(Some("demo"))?.unwrap().phase) };
            engine.oci_tick()?;
            assert_eq!(phase()?, "aborting");
            let down = |value: Value| -> Result<Value> {
                let model = OciProject::parse(&value)?;
                engine.admitted_compose(
                    &api::Session {
                        version: [0, 2],
                        engine: String::new(),
                        boot: "first".into(),
                        capabilities: vec![],
                        scope: String::new(),
                        max_request: 0,
                        max_reply: 0,
                    },
                    value,
                    model,
                    ComposeAction::Down {
                        request: "shutdown".into(),
                    },
                )
            };
            let mut stale = project.clone();
            stale["services"]["web"]["restart"] = json!("on-failure:1");
            assert_eq!(down(stale)?["outcome"], "conflict");
            assert_eq!(phase()?, "aborting");
            let receipt = down(project.clone())?;
            assert_eq!(receipt["outcome"], "pending");
            assert_eq!(receipt["generation"], id);
            assert_eq!(down(project.clone())?, receipt);
            assert_eq!(phase()?, "stopping");
            engine.oci_tick()?;
            assert_eq!(down(project.clone())?, receipt);
            // Stand in for the host's collection evidence only on the complete path.
            if finish {
                assert!(engine.load(&id)?.unwrap().1.remove);
                progress.remove = true;
                progress.clean = true;
                engine.save(&intent, &progress)?;
                engine.oci_tick()?;
            }
            crate::ledger::observe(&engine.db, false, "second")?;
            assert_eq!(phase()?, if finish { "down" } else { "recovery" });
            assert_eq!(
                down(project)?["outcome"],
                if finish { "ok" } else { "failed" }
            );
        }
        Ok(())
    }

    #[test]
    fn only_down_can_take_over_an_automatic_abort() {
        assert_eq!(transition_conflict("aborting", "down"), None);
        for op in ["up", "apply", "stop", "restart"] {
            assert!(transition_conflict("aborting", op).is_some());
        }
        for phase in ["updating", "pausing", "stopping", "recovery"] {
            assert!(transition_conflict(phase, "down").is_some());
        }
    }

    #[test]
    fn reserve_headroom_for_every_writable_root() {
        assert!(!snapshot_budget(0, 0));
        assert!(!snapshot_budget(1 << 30, 0));
        assert!(!snapshot_budget((1 << 30) + (384 << 20), 2));
        assert!(snapshot_budget((1 << 30) + (768 << 20) + 1, 2));
        assert!(!snapshot_budget(u64::MAX, usize::MAX));
    }

    #[test]
    fn require_fresh_monotonic_evidence() {
        assert_eq!(observation_tag("sfHa\n", 11), "healthy");
        assert_eq!(observation_tag("sfDa", 11), "degraded");
        assert_eq!(observation_tag("sfUa", 11), "unhealthy");
        for tag in ["sfHa", "sfHffff", "sfH-1", "healthy", "sfH"] {
            assert_eq!(observation_tag(tag, 3511), "unknown");
        }
    }
}
