//! A separate principal may request one operation on one independently
//! supervised member. Only the serial controller admits and commits work.
use super::*;
use api::control::{valid_target, Action, Outcome, Request, MAX, SOCKET, UID};
use std::sync::mpsc::{sync_channel, Receiver};

pub(crate) struct Control {
    project: String,
    revision: String,
    inbox: Receiver<(Instant, UnixStream, Request)>,
}

impl Control {
    pub(crate) fn tick(&self, engine: &Engine) {
        let Ok((at, mut s, req)) = self.inbox.try_recv() else {
            return;
        };
        if at.elapsed() > Duration::from_secs(2) {
            return;
        }
        let outcome = engine.control(self, req).unwrap_or(Outcome::Failed);
        // The client may already be gone. Never resubmit a mutation.
        if s.set_nonblocking(true).is_ok() {
            let _ = api::send(&mut s, &outcome, MAX);
        }
    }
}

fn resolve<'a>(
    key: &str,
    project: &str,
    items: &'a [(String, Member)],
) -> Result<&'a Member, Outcome> {
    if !valid_target(key) {
        return Err(Outcome::Denied);
    }
    if let Some((_, member)) = items
        .iter()
        .find(|(_, m)| format!("{project}-{}-1", m.name) == key)
    {
        return Ok(member);
    }
    let mut matches = items.iter().filter(|(id, _)| id.starts_with(key));
    let (_, first) = matches.next().ok_or(Outcome::Missing)?;
    if matches.next().is_some() {
        return Err(Outcome::Conflict);
    }
    Ok(first)
}

fn check(action: Action, halted: bool) -> Option<Outcome> {
    match (action, halted) {
        (Action::Start, false) | (Action::Stop, true) => Some(Outcome::Unchanged),
        (Action::Remove, false) => Some(Outcome::Conflict),
        _ => None,
    }
}

impl Engine {
    pub(crate) fn control_listener(&self, project: Option<&str>) -> Result<Option<Control>> {
        let Some(revision) = env::var_os("SKIFFLET_CONTROL_REVISION") else {
            return Ok(None);
        };
        let revision = revision
            .into_string()
            .map_err(|_| anyhow::anyhow!("invalid revision"))?;
        let project = project
            .context("control requires a scoped project")?
            .to_owned();
        ensure!(revision.len() == 64 && revision.bytes().all(|b| b.is_ascii_hexdigit()));
        ensure!(
            lan::offline()
                && hub::current()
                && hub::policy().is_some_and(|p| p.allow_oci_compose
                    && p.allow_private_network
                    && p.projects.contains_key(&revision))
        );
        let listener = Self::bind_projection(Path::new(SOCKET), UID)?;
        listener.set_nonblocking(false)?;
        let (tx, inbox) = sync_channel(1);
        // A partial request cannot stall native reconciliation. Keep only
        // one complete request queued and one bounded frame in progress.
        thread::Builder::new()
            .name("member-control".into())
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
        Ok(Some(Control {
            project,
            revision,
            inbox,
        }))
    }

    fn control(&self, scope: &Control, req: Request) -> Result<Outcome> {
        let project = &scope.project;
        let (action, target) = match req {
            Request::Status { receipt } => {
                if receipt.len() != 32 || !receipt.bytes().all(|b| b.is_ascii_hexdigit()) {
                    return Ok(Outcome::Denied);
                }
                let state:Option<String>=self.db.query_row(
                    "SELECT outcome FROM compose_receipts WHERE request=? AND project=? AND action IN ('docker-start','docker-stop','docker-restart','docker-remove')",
                    params![receipt,project],|row|row.get(0)).optional()?;
                return Ok(match state.as_deref() {
                    Some("pending") => Outcome::Pending(receipt),
                    Some("ok") => Outcome::Done,
                    None => Outcome::Missing,
                    _ => Outcome::Failed,
                });
            }
            Request::Apply { action, target } => (action, target),
        };
        let Some(g) = self.group(Some(project))?.filter(|g| g.phase != "down") else {
            return Ok(Outcome::Missing);
        };
        if g.revision != scope.revision || !hub::current() {
            return Ok(Outcome::Denied);
        }
        if g.phase != "running" || !self.network.owns_project(&g.generation) {
            return Ok(Outcome::Conflict);
        }
        let mut items = Vec::new();
        for member in self.members(&g)? {
            let r = member
                .intent
                .process
                .as_ref()
                .and_then(|p| p.recipe.as_ref())
                .context("recipe")?;
            if r.revision != g.revision
                || Some(r.epoch.as_str()) != hub::epoch()
                || !member.dependencies.is_empty()
                || !r.links.ports.is_empty()
                || member.budget != 0
                || member.intent.mounts.as_ref().is_none_or(|m| m.writable())
            {
                return Ok(Outcome::Denied);
            }
            if !member.halted && !member.running(self) {
                return Ok(Outcome::Conflict);
            }
            items.push((
                digest(format!("skifflet:container:{}", r.container)),
                member,
            ));
        }
        let m = match resolve(&target, project, &items) {
            Ok(m) => m,
            Err(e) => return Ok(e),
        };
        let old = &m.intent;
        if !m.halted {
            let f = fields(m.progress.events.get("created").context("process")?)?;
            host::live(old, &f, false)?;
        }
        if let Some(result) = check(action, m.halted) {
            return Ok(result);
        }
        let key = uuid()?;
        let op = match action {
            Action::Start => "docker-start",
            Action::Stop => "docker-stop",
            Action::Restart => "docker-restart",
            Action::Remove => "docker-remove",
        };
        let fingerprint = digest(serde_json::to_vec(&(
            &g.revision,
            &g.generation,
            &m.name,
            &old.id,
            op,
        ))?);
        if action == Action::Remove {
            // No writable layers are admitted here. Removing membership
            // leaves named volumes and historical attempt records intact.
            let tx = self.db.unchecked_transaction()?;
            ensure!(
                tx.execute(
                    "DELETE FROM oci_members WHERE generation=? AND service=? AND invocation=?",
                    params![g.generation, m.name, old.id]
                )? == 1
            );
            let last = items.len() == 1;
            if last {
                ensure!(tx.execute("UPDATE oci_projects SET phase='down' WHERE generation=? AND phase='running'",[&g.generation])?==1);
            }
            tx.execute(
                "INSERT INTO compose_receipts VALUES(?,?,?,?,'ok',?)",
                params![key, project, op, g.generation, fingerprint],
            )?;
            tx.commit()?;
            if last {
                self.network.release_project(&g.generation);
            }
            return Ok(Outcome::Done);
        }

        let (kind, candidate) = if action == Action::Stop {
            ("halt", serde_json::to_string(old)?)
        } else {
            // Re-admit the operator's immutable model. The client supplies no
            // image, arguments, environment, user, resource or network values.
            let mut model = OciProject::parse(&self.model(&g.revision)?)?;
            let grant = hub::policy()
                .and_then(|p| p.projects.get(&g.revision))
                .context("grant")?;
            for job in &mut model.jobs {
                job.uid = *grant.users.get(&job.name).context("identity")?;
            }
            let index = model
                .jobs
                .iter()
                .position(|j| j.name == m.name)
                .context("job")?;
            let (mut next, secret) = prepare(&model, grant, &g.revision)?
                .into_iter()
                .nth(index)
                .context("candidate")?;
            let mounts = old.mounts.as_ref().context("retained mounts")?;
            mounts.verify_sources()?;
            ensure!(mounts.compatible(secret.as_ref()));
            next.network = Some(g.generation.clone());
            let prior = old
                .process
                .as_ref()
                .and_then(|p| p.recipe.as_ref())
                .context("prior")?;
            let recipe = next
                .process
                .as_mut()
                .and_then(|p| p.recipe.as_mut())
                .context("recipe")?;
            recipe.created = prior.created;
            recipe.container.clone_from(&prior.container);
            ensure!(next.process == old.process && next.revision == old.revision);
            ("restart", serde_json::to_string(&next)?)
        };
        let tx = self.db.unchecked_transaction()?;
        tx.execute(
            "INSERT INTO compose_receipts VALUES(?,?,?,?,'pending',?)",
            params![key, project, op, g.generation, fingerprint],
        )?;
        tx.execute(
            "INSERT INTO oci_changes VALUES(?,?,0,?,?,?,?,'planned',?)",
            params![
                g.generation,
                key,
                m.name,
                old.id,
                g.revision,
                kind,
                candidate
            ],
        )?;
        ensure!(tx.execute("UPDATE oci_projects SET phase='updating',deadline=? WHERE generation=? AND phase='running'",params![now_ms()?+30000,g.generation])?==1);
        tx.commit()?;
        Ok(Outcome::Pending(key))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn require_stop_before_removal() {
        assert_eq!(check(Action::Remove, false), Some(Outcome::Conflict));
        assert_eq!(check(Action::Remove, true), None);
        assert_eq!(check(Action::Start, false), Some(Outcome::Unchanged));
        assert_eq!(check(Action::Stop, true), Some(Outcome::Unchanged));
        for halted in [false, true] {
            assert_eq!(check(Action::Restart, halted), None);
        }
    }
}
