//! Export a complete, bounded projection from the sole writer's committed view.
use super::*;
use crate::catalog::Cursor;

impl Engine {
    pub fn snapshot(&self, cursor: &mut Cursor) -> Result<Value> {
        // The controller is single-threaded. Close the SQLite cursor before
        // inspecting live identities. Never hold a transaction across host I/O.
        let ids = self
            .db
            .prepare("SELECT id FROM attempts ORDER BY rowid LIMIT 6")?
            .query_map([], |r| r.get(0))?
            .collect::<rusqlite::Result<Vec<String>>>()?;
        ensure!(ids.len() <= 5, "catalog history budget exceeded");
        let mut attempts = Vec::new();
        for id in ids {
            let (i, p) = self.load(&id)?.ok_or(anyhow::anyhow!("missing intent"))?;
            let service = match i.workload.as_str() {
                "checkout-a" | "checkout-b" => "checkout",
                "job-error" => "job",
                "setup-failure" => "setup",
                _ => anyhow::bail!("outside catalog fixture"),
            };
            let instance = p.events.contains_key("created").then_some(&i.instance);
            let phase = match p.phase.as_str() {
                "exited" if instance.is_none() => "creation_failed",
                "exited" => "exited",
                "running" if !p.stop && i.boot == self.boot => {
                    let child = fields(
                        p.events
                            .get("created")
                            .ok_or(anyhow::anyhow!("missing binding"))?,
                    )?;
                    ensure!(["pid", "start", "manager"]
                        .iter()
                        .all(|key| child.contains_key(*key)));
                    host::live(&i, &child, false)?;
                    "running"
                }
                _ => anyhow::bail!("incomplete checkpoint"),
            };
            let code = if phase == "exited" {
                p.result.as_ref().and_then(|r| r["code"].as_u64())
            } else {
                None
            };
            attempts.push(json!({
                "service":service,"revision":i.revision,"workload":i.workload,
                "invocation":id,"instance":instance,"phase":phase,"exit_code":code,
                "liveness":if phase=="running"{"live"}else{"stopped"},
                "drain":"unknown","interfaces":[],"endpoints":[],"endpoint_coverage":"unknown"
            }));
        }
        let report = cursor.frame(attempts)?;
        Ok(json!({"outcome":"ok","report":report}))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reject_incomplete_or_oversized_history() -> Result<()> {
        let e = Engine {
            db: Connection::open_in_memory()?,
            boot: "one".into(),
        };
        e.db.execute_batch(SQL)?;
        let mut cursor = Cursor::new()?;
        let mut i = Intent {
            storage: None,
            id: "a".repeat(32),
            instance: "b".repeat(32),
            boot: "one".into(),
            workload: "setup-failure".into(),
            revision: "v1".into(),
            schema: 1,
            profile: "before".into(),
            fixture: "private".into(),
            config_digest: String::new(),
        };
        i.config_digest = digest(i.config());
        e.db.execute(
            "INSERT INTO attempts VALUES(?, ?, ?, ?, 0)",
            params![
                i.id,
                i.workload,
                serde_json::to_string(&i)?,
                serde_json::to_string(&Progress::default())?
            ],
        )?;
        assert!(e.snapshot(&mut cursor).is_err());
        let p = Progress {
            phase: "exited".into(),
            result: Some(json!({"source":"launcher","status":"KILL"})),
            ..Default::default()
        };
        // Seed the isolated database directly. Engine::save also checks
        // privileged fault markers in the guest evidence directory.
        e.db.execute(
            "UPDATE attempts SET progress=?, resolved=1 WHERE id=?",
            params![serde_json::to_string(&p)?, i.id],
        )?;
        let report = e.snapshot(&mut cursor)?;
        let row = &report["report"]["attempts"][0];
        assert_eq!(row["phase"], "creation_failed");
        assert!(row["instance"].is_null());
        assert!(!report.to_string().contains(&i.instance));
        assert!(!report.to_string().contains("private"));
        for n in 1..6 {
            e.db.execute(
                "INSERT INTO attempts VALUES(?, 'setup-failure', '{}', '{}', 1)",
                [n],
            )?;
        }
        assert!(e
            .snapshot(&mut cursor)
            .unwrap_err()
            .to_string()
            .contains("budget"));
        Ok(())
    }
}
