//! Controller-owned replacement attempts. Wall time never authorizes a launch.
use super::*;

#[derive(Default)]
pub(super) struct Lifecycle {
    pub manual: bool,
    pub drained: bool,
    pub blocked: bool,
    pub restarts: u32,
    pub spent: u8,
}

impl Lifecycle {
    fn eligible(&self, policy: Restart, changed_boot: bool, code: i64) -> bool {
        if self.manual || self.blocked {
            return false;
        }
        if changed_boot {
            return self.drained && policy == Restart::UnlessStopped;
        }
        !self.drained
            && match policy {
                Restart::No => false,
                Restart::OnFailure(limit) => code != 0 && self.spent < limit.min(2),
                Restart::UnlessStopped => self.spent < 2,
            }
    }
}

impl Job {
    pub(super) fn pending(&self, e: &Engine, i: &Intent, p: &Progress) -> Result<bool> {
        if !i.service || p.phase != "exited" || !p.clean || (p.stop && !self.life.drained) {
            return Ok(false);
        }
        let result = p.result.as_ref().context("missing exit evidence")?;
        ensure!(result["source"] == "main");
        Ok(self
            .life
            .eligible(self.resources.restart, i.boot != e.boot, exit_code(result)?))
    }
}

impl Jobs {
    pub(super) fn reconcile_services(&self, e: &Engine) -> Result<()> {
        let now = Instant::now();
        if self.next_check.get() > now {
            return Ok(());
        }
        self.next_check.set(now + Duration::from_millis(200));
        let policy = hub::policy().context("service policy")?;
        if !policy.allow_job_restart {
            return Ok(());
        }
        let drain = Path::new(DRAIN).try_exists()?;
        let jobs = e.jobs(&self.scope, policy)?;
        self.retries
            .borrow_mut()
            .retain(|id, _| jobs.iter().any(|j| j.invocation.as_ref() == Some(id)));
        for j in &jobs {
            if let Err(err) = self.reconcile_job(e, j, drain) {
                eprintln!("service {} requires review: {err:#}", j.id);
            }
        }
        Ok(())
    }

    fn reconcile_job(&self, e: &Engine, j: &Job, drain: bool) -> Result<()> {
        let Some(id) = &j.invocation else {
            return Ok(());
        };
        let (i, mut p) = e.load(id)?.context("missing attempt")?;
        ensure!(i.workload == format!("job-{}", &j.id[..24]) && i.revision == j.revision);
        if !i.service {
            return Ok(());
        }
        // Stop intent is durable before any signal. Finish it even if the
        // controller exited between that write and the progress update.
        if drain || j.life.manual || (j.life.drained && i.boot == e.boot) {
            if i.boot == e.boot && p.phase == "running" && !p.stop {
                if drain && !j.life.manual && !j.life.drained {
                    ensure!(e.db.execute("UPDATE standalone SET drained=1 WHERE id=? AND invocation=? AND manual=0 AND retired=0",params![j.id,id])?==1);
                }
                p.stop = true;
                e.save(&i, &p)?;
            }
            return Ok(());
        }
        if !j.pending(e, &i, &p)? {
            return Ok(());
        }
        let deadline = *self
            .retries
            .borrow_mut()
            .entry(id.clone())
            .or_insert_with(|| Instant::now() + Duration::from_secs(1 + u64::from(j.life.spent)));
        if Instant::now() < deadline {
            return Ok(());
        }
        // Activation is recreated by the operator on every boot.
        let Some(marker) = activation()? else {
            return Ok(());
        };
        let result = (|| -> Result<()> {
            ensure!(
                hub::current() && self.scope.approved(&marker, j),
                "service grant changed"
            );
            ensure!(e.active()?.len() < profile::capacity());
            ensure!(
                self.launch(e, j, i.boot != e.boot)?["status"] == 202,
                "resource conflict"
            );
            Ok(())
        })();
        if result.is_err() {
            e.db.execute(
                "UPDATE standalone SET blocked=1 WHERE id=? AND invocation=?",
                params![j.id, id],
            )?;
        }
        result
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn retries_are_bounded_and_manual_stop_wins() {
        let mut l = Lifecycle::default();
        assert!(!l.eligible(Restart::No, false, 1));
        assert!(!l.eligible(Restart::OnFailure(2), false, 0));
        assert!(l.eligible(Restart::OnFailure(2), false, 1));
        assert!(l.eligible(Restart::UnlessStopped, false, 0));
        l.spent = 2;
        assert!(!l.eligible(Restart::OnFailure(2), false, 1));
        assert!(!l.eligible(Restart::UnlessStopped, false, 0));
        assert!(!l.eligible(Restart::UnlessStopped, true, 0));
        l.drained = true;
        assert!(l.eligible(Restart::UnlessStopped, true, 0));
        assert!(!l.eligible(Restart::OnFailure(2), true, 1));
        l.manual = true;
        assert!(!l.eligible(Restart::UnlessStopped, true, 0));
    }
    #[test]
    fn a_drain_is_not_a_same_boot_restart() {
        let mut l = Lifecycle {
            drained: true,
            ..Default::default()
        };
        assert!(!l.eligible(Restart::UnlessStopped, false, 143));
        l.blocked = true;
        assert!(!l.eligible(Restart::UnlessStopped, true, 143));
    }
}
