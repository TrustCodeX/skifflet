//! Single-owner cold return. Called once before serving requests, after the
//! durable boot observation has placed previous projects on review hold.
use super::*;

fn eligible(p: &Progress) -> bool {
    p.phase == "running"
        && !p.stop
        && !p.remove
        && !p.clean
        && !p.route_lost
        && p.result.is_none()
        && !p.events.contains_key("result")
        && ["launcher", "created", "handoff", "decision", "start"]
            .iter()
            .all(|k| p.events.contains_key(*k))
}

fn reviewed(
    db: &Connection,
    project: &str,
    generation: &str,
    revision: &str,
    boot: &str,
) -> Result<bool> {
    Ok(db.query_row(
        "SELECT (SELECT count(*) FROM oci_projects WHERE phase!='down')=1
         AND EXISTS (SELECT 1 FROM recovery_review WHERE generation=?1 AND prior_phase='running' AND boot=?2)
         AND EXISTS (SELECT 1 FROM compose_receipts WHERE generation=?1 AND action='up'
             AND project=?3 AND settings=?4 AND outcome='ok')
         AND NOT EXISTS (SELECT 1 FROM compose_receipts WHERE generation=?1
             AND (action!='up' OR outcome!='ok' OR settings!=?4 OR project!=?3))
         AND NOT EXISTS (SELECT 1 FROM oci_changes WHERE generation=?1)
         AND NOT EXISTS (SELECT 1 FROM compose_runs WHERE phase!='down')",
        params![generation,boot,project,revision], |row|row.get(0))?)
}

fn transfer(
    db: &Connection,
    g: &Group,
    old: &Intent,
    mut progress: Progress,
    next: &Intent,
    deadline: i64,
) -> Result<()> {
    let tx = db.unchecked_transaction()?;
    // The original invocation created this generation. A replacement can
    // never spend the same authorization, even across another cold boot.
    ensure!(old.id == g.generation && next.id != old.id && next.instance != old.instance);
    progress.phase = "interrupted".into();
    ensure!(
        tx.execute(
            "UPDATE attempts SET resolved=1,progress=? WHERE id=? AND resolved=0",
            params![serde_json::to_string(&progress)?, old.id]
        )? == 1
    );
    queue(&tx, next)?;
    ensure!(tx.execute("UPDATE oci_members SET invocation=? WHERE generation=? AND invocation=? AND service='web'",
        params![next.id,g.generation,old.id])?==1);
    ensure!(tx.execute("UPDATE oci_projects SET phase='starting',deadline=? WHERE generation=? AND revision=? AND phase='recovery'",
        params![deadline,g.generation,g.revision])?==1);
    tx.commit()?;
    Ok(())
}

impl Engine {
    pub(crate) fn resume_hosted(&self, prior: &str, binding: &str) -> Result<()> {
        let site = hub::hosted();
        let project = if let Some(site) = site {
            site.project.clone()
        } else {
            ensure!(delegation::policy().is_some());
            self.db.query_row(
                "SELECT project FROM oci_projects WHERE phase='recovery'",
                [],
                |r| r.get::<_, String>(0),
            )?
        };
        let Some(g) = self.group(Some(&project))? else {
            return Ok(());
        };
        if g.phase != "recovery" {
            return Ok(());
        }
        ensure!(
            prior != self.boot
                && reviewed(&self.db, &project, &g.generation, &g.revision, &self.boot)?,
            "deployment is not eligible"
        );
        let mut members = self.members(&g)?;
        ensure!(
            members.len() == 1 && self.active()? == [g.generation.clone()],
            "ambiguous or spent owner"
        );
        let m = members.pop().unwrap();
        let old = m.intent;
        ensure!(
            m.name == "web"
                && site.is_none_or(|s| m.image == s.image)
                && m.dependencies.is_empty()
                && m.budget == 0
                && m.restarts == 0
                && !m.halted
                && eligible(&m.progress)
                && old.id == g.generation
                && old.boot == prior
                && token(&old.instance)
                && old.storage.is_none()
                && old.mounts.is_none(),
            "prior owner unavailable"
        );
        // Re-read all launch evidence, including an exit which may have
        // reached disk just before the power cut but never reached SQLite.
        let mut evidence = Progress::default();
        evidence.import(&old)?;
        ensure!(
            evidence.result.is_none() && evidence.events == m.progress.events,
            "launch evidence diverged"
        );

        let model = self.model(&g.revision)?;
        if let Some(s) = site {
            ensure!(s.admits(&model), "changed model");
        } else {
            delegation::policy().context("delegation")?.model(&model)?;
            ensure!(model["services"]["web"]["image"] == m.image && model["name"] == project);
        }
        let mut plan = OciProject::parse(&model)?;
        ensure!(
            plan.network == g.network
                && plan.jobs.len() == 1
                && !plan.stateful()
                && !plan.extended()
        );
        let grant = hub::policy()
            .and_then(|p| p.projects.get(&g.revision))
            .or_else(delegation::grant)
            .context("missing grant")?;
        ensure!(grant.users.len() == 1 && grant.users.get("web") == Some(&65532));
        plan.jobs[0].uid = 65532;
        let (mut next, secret) = prepare(&plan, grant, &g.revision)?
            .pop()
            .context("missing site")?;
        ensure!(secret.is_none() && next.boot == self.boot);
        let mut leases = lan::Lan::default();
        leases.project = Some(g.generation.clone());
        let lease = leases.reserve(&mut next)?;
        leases.commit(lease);
        next.config_digest = digest(next.config());

        // Only newly allocated execution identifiers and timestamps may differ.
        let mut expected = serde_json::from_slice::<Intent>(&serde_json::to_vec(&old)?)?;
        expected.id.clone_from(&next.id);
        expected.instance.clone_from(&next.instance);
        expected.boot.clone_from(&next.boot);
        expected.config_digest.clone_from(&next.config_digest);
        let previous = expected
            .process
            .as_mut()
            .and_then(|p| p.recipe.as_mut())
            .context("missing site recipe")?;
        let fresh = next
            .process
            .as_ref()
            .and_then(|p| p.recipe.as_ref())
            .context("missing admission")?;
        ensure!(token(&previous.container));
        previous.container.clone_from(&fresh.container);
        previous.created = fresh.created;
        ensure!(expected == next, "changed launch intent");
        ensure!(
            hub::boot_binding()?.as_deref() == Some(binding),
            "boot binding drift"
        );
        transfer(&self.db, &g, &old, m.progress, &next, now_ms()? + 30000)?;
        self.network.install_project(leases);
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn running() -> Progress {
        let mut p = Progress {
            phase: "running".into(),
            ..Default::default()
        };
        for name in ["launcher", "created", "handoff", "decision", "start"] {
            p.events.insert(name.into(), "record".into());
        }
        p
    }

    #[test]
    fn only_an_uninterrupted_owner_is_eligible() {
        assert!(eligible(&running()));
        for flag in ["stop", "remove", "clean", "route_lost"] {
            let mut p = serde_json::to_value(running()).unwrap();
            p[flag] = json!(true);
            assert!(!eligible(&serde_json::from_value(p).unwrap()));
        }
        let mut p = running();
        p.events.remove("start");
        assert!(!eligible(&p));
        let mut p = running();
        p.result = Some(json!({"kind":"exited"}));
        assert!(!eligible(&p));
        for phase in [
            "held",
            "requested",
            "stopping",
            "unknown",
            "quarantine",
            "exited",
            "interrupted",
        ] {
            let mut p = running();
            p.phase = phase.into();
            assert!(!eligible(&p));
        }
    }

    fn database() -> Result<Connection> {
        let db = Connection::open_in_memory()?;
        for schema in [SQL, PROJECT_SQL, SCHEMA] {
            db.execute_batch(schema)?;
        }
        assert!(ledger::observe(&db, true, "first")?.is_none());
        db.execute_batch(
            "INSERT INTO oci_projects VALUES ('original','demo','rev','lan','running',0);
            INSERT INTO compose_receipts VALUES ('request','demo','up','original','ok','rev');",
        )?;
        Ok(db)
    }

    #[test]
    fn a_same_boot_or_second_observation_cannot_replay() -> Result<()> {
        let db = database()?;
        assert!(ledger::observe(&db, false, "first")?.is_none());
        assert_eq!(
            ledger::observe(&db, false, "second")?.as_deref(),
            Some("first")
        );
        assert!(reviewed(&db, "demo", "original", "rev", "second")?);
        assert!(!reviewed(&db, "demo", "original", "other", "second")?);
        assert!(ledger::observe(&db, false, "second")?.is_none());
        ledger::observe(&db, false, "third")?;
        assert!(!reviewed(&db, "demo", "original", "rev", "third")?);
        Ok(())
    }

    #[test]
    fn stops_partial_deployments_and_ambiguous_ownership_hold() -> Result<()> {
        for update in [
            "UPDATE oci_projects SET phase='stopped'",
            "UPDATE oci_projects SET phase='stopping'",
            "UPDATE oci_projects SET phase='starting'",
            "UPDATE oci_projects SET phase='down'",
            "UPDATE compose_receipts SET outcome='pending'",
            "UPDATE compose_receipts SET action='down'",
            "DELETE FROM compose_receipts",
            "INSERT INTO oci_projects VALUES ('other','other','rev','lan','running',0)",
        ] {
            let db = database()?;
            db.execute_batch(update)?;
            ledger::observe(&db, false, "second")?;
            assert!(
                !reviewed(&db, "demo", "original", "rev", "second")?,
                "{update}"
            );
        }
        Ok(())
    }

    fn attempt(id: &str) -> Result<Intent> {
        Ok(serde_json::from_value(json!({
            "id":id,"instance":id,"workload":"web","boot":id,
            "profile":"test","fixture":"","config_digest":"","revision":"test","schema":1
        }))?)
    }

    #[test]
    fn failure_rolls_back_and_a_replacement_cannot_spend_again() -> Result<()> {
        let db = database()?;
        ledger::observe(&db, false, "second")?;
        let g = Group {
            generation: "original".into(),
            revision: "rev".into(),
            phase: "recovery".into(),
            network: "lan".into(),
            deadline: 0,
        };
        let old = attempt("original")?;
        let next = attempt("replacement")?;
        queue(&db, &old)?;
        db.execute_batch(
            "INSERT INTO oci_members VALUES ('original',0,'web','image','{}',0,0,'original');
        CREATE TRIGGER fail BEFORE UPDATE ON oci_projects BEGIN SELECT RAISE(ABORT,'fault'); END;",
        )?;
        assert!(transfer(&db, &g, &old, running(), &next, 40).is_err());
        assert_eq!(
            db.query_row("SELECT count(*) FROM attempts", [], |r| r.get::<_, u32>(0))?,
            1
        );
        db.execute_batch("DROP TRIGGER fail;")?;
        transfer(&db, &g, &old, running(), &next, 40)?;
        assert!(db.prepare("SELECT 1 FROM attempts WHERE id='original' AND resolved=1 AND json_extract(progress,'$.phase')='interrupted' AND json_extract(progress,'$.result') IS NULL")?.exists([])?);
        assert!(db.prepare("SELECT 1 FROM oci_members JOIN attempts ON invocation=id WHERE id='replacement' AND resolved=0")?.exists([])?);
        db.execute_batch("UPDATE oci_projects SET phase='running'")?;
        ledger::observe(&db, false, "third")?;
        assert!(transfer(&db, &g, &next, running(), &attempt("another")?, 50).is_err());
        Ok(())
    }
}
