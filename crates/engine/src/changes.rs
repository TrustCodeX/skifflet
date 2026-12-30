//! Durable, ordered changes to a fixed service graph. Never wait in a transaction.
use super::*;

use crate::checkpoint;

pub(super) struct Request<'a> {
    pub op: &'a str,
    pub key: &'a str,
    pub fingerprint: &'a str,
    pub selected: Option<&'a str>,
    pub target: &'a str,
}

struct Change {
    request: String,
    service: String,
    owner: String,
    kind: String,
    phase: String,
    candidate: Intent,
}

fn recipe(i: &Intent) -> Result<&oci::Recipe> {
    i.process
        .as_ref()
        .and_then(|p| p.recipe.as_ref())
        .context("missing effective recipe")
}

fn ready(e: &Engine, m: &Member) -> bool {
    m.running(e) && (m.intent.probe.is_none() || m.health(e) == "healthy")
}

impl Engine {
    pub(super) fn change_view(&self, group: Option<&Group>) -> Result<Vec<Value>> {
        let Some(g) = group else { return Ok(vec![]) };
        let mut q=self.db.prepare("SELECT request,service,kind,phase,target,owner FROM oci_changes WHERE generation=?1 AND request=(SELECT request FROM oci_changes WHERE generation=?1 ORDER BY rowid DESC LIMIT 1) ORDER BY position")?;
        let rows=q.query_map([&g.generation],|r|Ok(json!({"request":r.get::<_,String>(0)?,"service":r.get::<_,String>(1)?,"action":r.get::<_,String>(2)?,"phase":r.get::<_,String>(3)?,"target_revision":r.get::<_,String>(4)?,"previous_invocation":r.get::<_,String>(5)?})))?;
        Ok(rows.collect::<rusqlite::Result<_>>()?)
    }
    pub(super) fn service_revision(&self, member: &Member) -> Result<String> {
        let config = recipe(&member.intent)?;
        let model = self.model(&config.revision)?;
        let service = model["services"]
            .get(&member.name)
            .context("unknown service")?;
        let credential = member
            .intent
            .mounts
            .as_ref()
            .and_then(mounts::Mounts::secret_version);
        Ok(digest(serde_json::to_vec(&(
            service, config.uid, credential,
        ))?))
    }
    pub(super) fn model(&self, revision: &str) -> Result<Value> {
        let raw: String = self.db.query_row(
            "SELECT model FROM oci_models WHERE revision=?",
            [revision],
            |r| r.get(0),
        )?;
        ensure!(
            digest(raw.as_bytes()) == revision,
            "model revision mismatch"
        );
        Ok(serde_json::from_str(&raw)?)
    }

    pub(super) fn begin_changes(
        &self,
        g: &Group,
        project: &Value,
        model: &mut OciProject,
        r: Request<'_>,
    ) -> Result<Value> {
        let refused = |reason: &str| json!({"outcome":"rejected","reason":reason});
        let stopped = g.phase == "stopped";
        if !matches!(g.phase.as_str(), "running" | "partial" | "stopped")
            || stopped && (r.selected.is_some() || g.revision != r.target)
            || (!stopped && !self.network.owns_project(&g.generation))
        {
            return Ok(conflict("operation requires a recoverable generation"));
        }
        let Some(grant) = hub::policy().and_then(|p| p.projects.get(r.target)) else {
            return Ok(refused("project revision not granted"));
        };
        let members = self.members(g)?;
        if grant.users.len() != model.jobs.len()
            || members.len() != model.jobs.len()
            || r.selected
                .is_some_and(|s| !members.iter().any(|m| m.name == s))
        {
            return Ok(refused("unknown service or topology change"));
        }
        for job in &mut model.jobs {
            let Some(uid) = grant.users.get(&job.name) else {
                return Ok(refused("missing identity"));
            };
            job.uid = *uid;
        }
        let Ok(prepared) = prepare(model, grant, r.target) else {
            return Ok(refused("changed service admission failed"));
        };
        let mut changes = vec![];
        let mut leases = lan::Lan::default();
        leases.project = Some(g.generation.clone());
        for ((m, job), (mut next, secret)) in members.iter().zip(&model.jobs).zip(prepared) {
            let old = &m.intent;
            let prior = recipe(old)?;
            let last = self.model(&prior.revision)?;
            let prior_service = &last["services"][&m.name];
            let desired = &project["services"][&job.name];
            if job.name != m.name
                || prior.uid != job.uid
                || prior.links != job.links
                || last["networks"] != project["networks"]
                || last["volumes"] != project["volumes"]
                || ["volumes", "read_only", "secrets", "depends_on"]
                    .iter()
                    .any(|key| prior_service[*key] != desired[*key])
                || (job.image != m.image && !job.mounts.is_empty())
                || m.dependencies != job.dependencies
                || m.progress.phase == "unknown"
                || old
                    .mounts
                    .as_ref()
                    .is_none_or(|p| !p.compatible(secret.as_ref()) || p.verify_sources().is_err())
            {
                return Ok(refused(
                    "unsafe owner, credentials, dependency or attachment change",
                ));
            }
            let changed = prior_service != desired;
            let restart =
                stopped || (r.op == "restart" && r.selected.is_none_or(|name| name == m.name));
            let kind = if changed {
                "replace"
            } else if restart {
                "restart"
            } else if g.phase == "partial" && !m.running(self) {
                "replace"
            } else {
                "reuse"
            };
            if kind == "reuse" && !m.running(self) && !completed(m, &members) {
                return Ok(conflict("unavailable service"));
            }
            if kind != "reuse" && completed(m, &members) {
                return Ok(conflict(
                    "completed prerequisite requires explicit recreation",
                ));
            }
            next.network = Some(g.generation.clone());
            if kind != "replace" {
                let candidate = next
                    .process
                    .as_mut()
                    .and_then(|p| p.recipe.as_mut())
                    .context("missing candidate recipe")?;
                candidate.container.clone_from(&prior.container);
                candidate.created = prior.created;
            }
            if stopped && r.op != "plan" {
                let Ok(ep) = leases.reserve(&mut next) else {
                    return Ok(conflict("resume listener unavailable"));
                };
                leases.commit(ep);
            }
            changes.push((m, kind, next));
        }
        if r.op == "plan" {
            return Ok(
                json!({"outcome":"ok","generation":g.generation,"revision":g.revision,"target_revision":r.target,"reserved":false,"services":changes.iter().map(|(m,kind,_)|json!({
                "service":m.name,"action":kind,"interruption":*kind!="reuse"&&!stopped,"invocation":m.intent.id,
                "retained_volumes":m.intent.mounts.as_ref().map(|p|p.view()["volumes"].clone()),
                "retain_root":*kind!="replace"&&m.intent.mounts.as_ref().is_some_and(mounts::Mounts::writable)
            })).collect::<Vec<_>>()}),
            );
        }
        let tx = self.db.unchecked_transaction()?;
        tx.execute(
            "INSERT OR IGNORE INTO oci_models VALUES(?,?)",
            params![r.target, serde_json::to_string(project)?],
        )?;
        tx.execute(
            "INSERT INTO compose_receipts VALUES(?,?,?,?,'pending',?)",
            params![r.key, model.name, r.op, g.generation, r.fingerprint],
        )?;
        for (pos, (m, kind, next)) in changes.iter().enumerate() {
            let phase = if *kind == "reuse" { "done" } else { "planned" };
            tx.execute(
                "INSERT INTO oci_changes VALUES(?,?,?,?,?,?,?,?,?)",
                params![
                    g.generation,
                    r.key,
                    pos,
                    m.name,
                    m.intent.id,
                    r.target,
                    kind,
                    phase,
                    serde_json::to_string(next)?
                ],
            )?;
        }
        ensure!(tx.execute("UPDATE oci_projects SET phase='updating',deadline=? WHERE generation=? AND revision=? AND phase=?",params![now_ms()?+30000,g.generation,g.revision,g.phase])?==1);
        tx.commit()?;
        if stopped {
            self.network.install_project(leases);
        }
        Ok(
            json!({"outcome":"pending","request":r.key,"action":r.op,"generation":g.generation,"project":model.name}),
        )
    }

    fn finish_changes(&self, g: &Group, success: bool) -> Result<()> {
        let tx = self.db.unchecked_transaction()?;
        let (key,target):(String,String)=tx.query_row("SELECT c.request,c.target FROM oci_changes c JOIN compose_receipts r USING(generation,request) WHERE generation=? AND r.outcome='pending' LIMIT 1",[&g.generation],|r|Ok((r.get(0)?,r.get(1)?)))?;
        let (phase, result, revision) = if success {
            ("running", "ok", target)
        } else {
            tx.execute("UPDATE oci_changes SET phase=CASE phase WHEN 'planned' THEN 'blocked' ELSE 'failed' END WHERE generation=? AND request=? AND phase!='done'",params![g.generation,key])?;
            ("partial", "failed", g.revision.clone())
        };
        ensure!(tx.execute("UPDATE oci_projects SET revision=?,phase=? WHERE generation=? AND phase='updating'",params![revision,phase,g.generation])?==1);
        ensure!(tx.execute("UPDATE compose_receipts SET outcome=? WHERE generation=? AND request=? AND outcome='pending'",params![result,g.generation,key])?==1);
        checkpoint("before-receipt")?;
        tx.commit()?;
        checkpoint("after-receipt")?;
        Ok(())
    }

    pub(super) fn tick_changes(&self, g: &Group, members: &[Member]) -> Result<()> {
        let change=self.db.query_row("SELECT c.request,c.service,c.owner,c.kind,c.phase,c.candidate FROM oci_changes c JOIN compose_receipts r USING(generation,request) WHERE generation=? AND r.outcome='pending' AND c.phase!='done' ORDER BY c.position LIMIT 1",[&g.generation],
            |r| Ok((r.get(0)?,r.get(1)?,r.get(2)?,r.get(3)?,r.get(4)?,r.get::<_,String>(5)?))).optional()?;
        if !self.network.owns_project(&g.generation) || !hub::current() {
            return self.finish_changes(g, false);
        }
        let Some((request, service, owner, kind, phase, raw)) = change else {
            return self.finish_changes(
                g,
                members
                    .iter()
                    .all(|m| m.halted || m.running(self) || completed(m, members)),
            );
        };
        let change = Change {
            request,
            service,
            owner,
            kind,
            phase,
            candidate: serde_json::from_str(&raw)?,
        };
        let m = members
            .iter()
            .find(|m| m.name == change.service)
            .context("missing service")?;
        if change.candidate.boot != self.boot || now_ms()? >= g.deadline {
            return self.finish_changes(g, false);
        }
        if change.phase == "starting" {
            ensure!(change.candidate.id == m.intent.id);
            if m.progress.result.is_some() || m.health(self) == "unhealthy" {
                self.network.withdraw(&m.intent.id);
                return self.finish_changes(g, false);
            }
            if ready(self, m) {
                checkpoint("after-start")?;
                let f = fields(
                    m.progress
                        .events
                        .get("created")
                        .context("missing created event")?,
                )?;
                if self.network.promote(&m.intent, &f).is_err() {
                    self.network.withdraw(&m.intent.id);
                    return self.finish_changes(g, false);
                }
                ensure!(self.db.execute("UPDATE oci_changes SET phase='done' WHERE generation=? AND request=? AND service=? AND phase='starting'",params![g.generation,change.request,change.service])?==1);
            }
            return Ok(());
        }
        ensure!(change.owner == m.intent.id);
        if !m.blockers(self, members).is_empty() {
            return Ok(());
        }
        if change.phase == "planned" {
            ensure!(self.db.execute("UPDATE oci_changes SET phase='stopping' WHERE generation=? AND request=? AND service=? AND phase='planned'",params![g.generation,change.request,change.service])?==1);
            return Ok(());
        }
        ensure!(change.phase == "stopping");
        if !m.progress.clean {
            let mut p = self.load(&m.intent.id)?.context("lost owner")?.1;
            if !p.stop || !p.remove {
                p.stop = true;
                p.remove = true;
                self.save(&m.intent, &p)?;
            }
            return Ok(());
        }
        if change.kind == "halt" {
            if m.progress.phase != "exited"
                || m.progress
                    .result
                    .as_ref()
                    .and_then(|v| v["code"].as_i64())
                    .is_none()
            {
                return self.finish_changes(g, false);
            }
            ensure!(self.db.execute("UPDATE oci_changes SET phase='done' WHERE generation=? AND request=? AND owner=? AND phase='stopping'",params![g.generation,change.request,change.owner])?==1);
            return Ok(());
        }
        if let Err(err) = self.transfer(g, m, change) {
            eprintln!("transfer paused: {err:#}");
            return self.finish_changes(g, false);
        }
        Ok(())
    }
    fn transfer(&self, g: &Group, m: &Member, change: Change) -> Result<()> {
        let mut next = change.candidate;
        let revision = &recipe(&next)?.revision;
        let model = OciProject::parse(&self.model(revision)?)?;
        let job = model
            .jobs
            .iter()
            .find(|j| j.name == m.name)
            .context("missing service")?;
        let old = m.intent.mounts.as_ref().context("missing retained plan")?;
        old.verify_sources()?;
        checkpoint("before-reservation")?;
        let lease = if self.network.reserved(&next) {
            None
        } else {
            self.network.reserve(&mut next)?
        };
        checkpoint("after-reservation")?;
        ensure!(next.network.as_ref() == Some(&g.generation));
        next.mounts = Some(old.next(&next.id, change.kind == "replace")?);
        next.config_digest = digest(next.config());
        let tx = self.db.unchecked_transaction()?;
        queue(&tx, &next)?;
        ensure!(tx.execute("UPDATE oci_members SET invocation=?,image=?,budget=?,restarts=0 WHERE generation=? AND invocation=?",params![next.id,job.image,job.retries,g.generation,change.owner])?==1);
        ensure!(tx.execute("UPDATE oci_changes SET phase='starting' WHERE generation=? AND request=? AND service=? AND phase='stopping'",params![g.generation,change.request,change.service])?==1);
        checkpoint("before-transfer")?;
        tx.commit()?;
        checkpoint("after-transfer")?;
        self.network.commit(lease);
        self.network.hold(&next)?;
        checkpoint("before-start")?;
        if change.kind == "replace" {
            old.retire()?;
        }
        Ok(())
    }
}
