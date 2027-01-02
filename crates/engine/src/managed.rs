//! Durable managed-mode decisions. One serialized controller owns this ledger.
use anyhow::{ensure, Result};
use rusqlite::{params, Connection};
use serde_json::{json, Value};

pub const SCHEMA: &str = "
 CREATE TABLE IF NOT EXISTS managed_boot(
 generation TEXT PRIMARY KEY REFERENCES oci_projects(generation),
 owner TEXT NOT NULL, boot TEXT NOT NULL, since INTEGER,
 failures INTEGER NOT NULL DEFAULT 0, counted TEXT, reason TEXT, shutdown INTEGER NOT NULL DEFAULT 0);
 CREATE TABLE IF NOT EXISTS managed_claim(
 generation TEXT NOT NULL REFERENCES oci_projects(generation),
 boot TEXT NOT NULL, owner TEXT UNIQUE NOT NULL, PRIMARY KEY(generation,boot));";

pub fn conflict(code: &str, reason: &str) -> Value {
    json!({"outcome":"conflict","code":code,"reason":reason})
}

pub fn gate(phase: &str, op: &str) -> Option<Value> {
    match phase {
        "recovering" | "recovery" => Some(conflict("recovering", "boot recovery in progress")),
        "recovery_hold" if op != "down" => Some(conflict("recovery_hold", "release with down")),
        _ => None,
    }
}

// A claim is inserted in the same transaction as the new invocation.
pub fn claim(
    db: &Connection,
    g: &str,
    prior: &str,
    boot: &str,
    old: &str,
    new: &str,
) -> Result<()> {
    ensure!(boot != prior && old != new);
    db.execute(
        "INSERT INTO managed_claim VALUES(?,?,?)",
        params![g, boot, new],
    )?;
    ensure!(
        db.execute(
            "UPDATE managed_boot SET owner=?,boot=?,since=NULL,shutdown=0,reason=NULL
 WHERE generation=? AND owner=? AND boot=? AND failures<3 AND reason IS NULL",
            params![new, boot, g, old, prior]
        )? == 1
    );
    Ok(())
}

pub fn ready(db: &Connection, g: &str, id: &str, boot: &str, now: i64) -> Result<()> {
    db.execute(
        "INSERT INTO managed_boot(generation,owner,boot,since) VALUES(?,?,?,?)
 ON CONFLICT(generation) DO UPDATE SET since=excluded.since
 WHERE owner=excluded.owner AND boot=excluded.boot AND since IS NULL AND reason IS NULL",
        params![g, id, boot, now],
    )?;
    Ok(())
}

pub fn stable(db: &Connection, g: &str, id: &str, boot: &str, now: i64) -> Result<()> {
    db.execute(
        "UPDATE managed_boot SET failures=0 WHERE generation=? AND owner=? AND boot=?
 AND failures>0 AND since<=? AND reason IS NULL",
        params![g, id, boot, now - 300_000],
    )?;
    Ok(())
}

pub fn service_failure(result: &Value) -> bool {
    result["source"] == "main"
        && result["kind"] == "exited"
        && result["code"].as_u64().is_some_and(|c| c > 0)
}

pub fn hold(db: &Connection, g: &str, reason: &str) -> Result<()> {
    let tx = db.unchecked_transaction()?;
    // Interrupted first starts can lack a readiness record.
    tx.execute(
        "UPDATE managed_boot SET reason=?,since=NULL WHERE generation=?",
        params![reason, g],
    )?;
    tx.execute(
        "UPDATE recovery_review SET reason=? WHERE generation=?",
        params![reason, g],
    )?;
    ensure!(
        tx.execute(
            "UPDATE oci_projects SET phase='recovery_hold',deadline=0 WHERE generation=?
 AND phase IN ('recovery','recovering','running','stopping','failed')",
            [g]
        )? == 1
    );
    tx.execute(
        "UPDATE compose_receipts SET outcome='failed' WHERE generation=? AND outcome='pending'",
        [g],
    )?;
    tx.commit()?;
    Ok(())
}

pub fn reason(db: &Connection, g: &str) -> Result<String> {
    Ok(db.query_row(
        "SELECT coalesce((SELECT reason FROM managed_boot WHERE generation=?1),
 (SELECT reason FROM recovery_review WHERE generation=?1),'ownership_uncertain')",
        [g],
        |r| r.get(0),
    )?)
}

// Only a verified non-zero main exit is chargeable. A failed generation
// may retry on the next host boot until the streak reaches the hold limit.
pub fn failed(db: &Connection, g: &str, id: &str, boot: &str) -> Result<()> {
    let tx = db.unchecked_transaction()?;
    ensure!(tx.execute("UPDATE managed_boot SET failures=failures+1,counted=owner,since=NULL,
 reason=CASE WHEN failures>=2 THEN 'failure_budget_exhausted' WHEN (SELECT phase FROM oci_projects WHERE generation=managed_boot.generation)='recovering' THEN 'service_failed' END
 WHERE generation=? AND owner=? AND boot=? AND counted IS NOT owner AND shutdown=0 AND reason IS NULL",
 params![g,id,boot])?==1);
    ensure!(
        tx.execute(
            "UPDATE oci_projects SET phase=CASE WHEN
 phase='recovering' OR (SELECT failures FROM managed_boot WHERE generation=?1)>=3 THEN 'recovery_hold' ELSE 'failed' END,
 deadline=0 WHERE generation=?1 AND phase IN ('running','recovering')",
            [g]
        )? == 1
    );
    tx.commit()?;
    Ok(())
}

pub fn observe_change(
    tx: &Connection,
    prior: Option<&str>,
    boot: &str,
    managed: bool,
) -> Result<()> {
    if managed {
        tx.execute("UPDATE oci_projects SET phase='running' WHERE phase='failed' AND generation IN
            (SELECT generation FROM managed_boot WHERE counted=owner AND failures BETWEEN 1 AND 2 AND reason IS NULL AND boot=?)",[prior])?;
    }
    tx.execute("INSERT OR REPLACE INTO recovery_review SELECT generation,phase,'boot changed, ownership review required',? FROM oci_projects WHERE phase NOT IN ('down','stopped','failed','recovery_hold')",[boot])?;
    tx.execute_batch("UPDATE oci_projects SET phase='recovery',deadline=0 WHERE phase NOT IN ('down','stopped','failed','recovery_hold');
            UPDATE compose_receipts SET outcome='failed' WHERE outcome='pending' AND generation IN (SELECT generation FROM oci_projects WHERE phase='recovery');
            UPDATE oci_changes SET phase='interrupted' WHERE phase IN ('planned','stopping','starting') AND generation IN (SELECT generation FROM oci_projects WHERE phase='recovery');")?;
    Ok(())
}

pub fn change_owner(
    tx: &Connection,
    g: &str,
    revision: &str,
    old: &str,
    next: &str,
    deadline: i64,
    managed: bool,
) -> Result<()> {
    ensure!(tx.execute("UPDATE oci_members SET invocation=? WHERE generation=? AND invocation=? AND service='web'",
        params![next,g,old])?==1);
    ensure!(tx.execute("UPDATE oci_projects SET phase=CASE WHEN ?4 THEN 'recovering' ELSE 'starting' END,deadline=?1 WHERE generation=?2 AND revision=?3 AND phase='recovery'",
        params![deadline,g,revision,managed])?==1);
    Ok(())
}

pub fn freeze(tx: &Connection, boot: &str) -> Result<()> {
    tx.execute("UPDATE managed_boot SET shutdown=1 WHERE boot=? AND generation IN
          (SELECT p.generation FROM oci_projects p JOIN oci_members m USING(generation)
           JOIN attempts a ON a.id=m.invocation WHERE p.phase='running' AND m.invocation=managed_boot.owner
           AND a.resolved=0 AND json_extract(a.progress,'$.phase')='running'
           AND NOT json_extract(a.progress,'$.stop'))",[boot])?;

    Ok(())
}

#[derive(Debug, PartialEq)]
pub enum Teardown {
    Finish,
    Drain,
    Hold,
}

pub fn teardown(absent: bool, prior_boot: bool, clean: bool, phase: &str) -> Teardown {
    let uncertain =
        prior_boot || clean || matches!(phase, "unknown" | "interrupted" | "quarantine");
    if absent && (uncertain || matches!(phase, "held" | "requested")) {
        Teardown::Finish
    } else if uncertain || matches!(phase, "held" | "requested") {
        Teardown::Hold
    } else {
        Teardown::Drain
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn db() -> Result<Connection> {
        let db = Connection::open_in_memory()?;
        db.execute_batch("PRAGMA foreign_keys=ON;
  CREATE TABLE oci_projects(generation TEXT PRIMARY KEY,revision,phase,deadline);
  CREATE TABLE oci_members(generation,service,invocation);
  CREATE TABLE attempts(id,resolved,progress);
  INSERT INTO attempts VALUES('a0',0,'{\"phase\":\"running\",\"stop\":false}'),('b0',0,'{\"phase\":\"running\",\"stop\":false}');
  CREATE TABLE recovery_review(generation PRIMARY KEY,prior_phase,reason,boot);
  CREATE TABLE compose_receipts(generation,outcome);
  CREATE TABLE oci_changes(generation,phase);
  INSERT INTO oci_projects VALUES('a','rev','running',0),('b','rev','running',0),('off','rev','down',0);
  INSERT INTO oci_members VALUES('a','web','a0'),('b','web','b0');")?;
        db.execute_batch(SCHEMA)?;
        for g in ["a", "b"] {
            ready(&db, g, &format!("{g}0"), "0", 0)?;
        }
        Ok(db)
    }
    fn phase(db: &Connection, g: &str) -> Result<String> {
        Ok(db.query_row(
            "SELECT phase FROM oci_projects WHERE generation=?",
            [g],
            |r| r.get(0),
        )?)
    }
    fn transition(db: &Connection, g: &str, boot: i32) -> Result<()> {
        let tx = db.unchecked_transaction()?;
        let prior = (boot - 1).to_string();
        let old = format!("{g}{prior}");
        let next = format!("{g}{boot}");
        claim(&tx, g, &prior, &boot.to_string(), &old, &next)?;
        change_owner(&tx, g, "rev", &old, &next, 30000, true)?;
        tx.commit()?;
        Ok(())
    }
    fn running(db: &Connection, g: &str, boot: i32) -> Result<()> {
        ensure!(phase(db, g)? == "recovering");
        db.execute(
            "INSERT INTO attempts SELECT ?,0,progress FROM attempts LIMIT 1",
            [format!("{g}{boot}")],
        )?;
        ready(db, g, &format!("{g}{boot}"), &boot.to_string(), 10)?;
        db.execute(
            "UPDATE oci_projects SET phase='running' WHERE generation=?",
            [g],
        )?;
        Ok(())
    }
    #[test]
    fn two_projects_clean_returns_and_short_boot_intervals() -> Result<()> {
        let db = db()?;
        for boot in 1..=5 {
            if boot <= 2 {
                freeze(&db, &(boot - 1).to_string())?;
                assert_eq!(
                    db.query_row("SELECT sum(shutdown) FROM managed_boot", [], |r| r
                        .get::<_, usize>(0))?,
                    2
                );
            }
            observe_change(&db, Some(&(boot - 1).to_string()), &boot.to_string(), true)?;
            for g in ["a", "b"] {
                transition(&db, g, boot)?;
                assert!(transition(&db, g, boot).is_err());
                running(&db, g, boot)?;
            }
            assert_eq!(phase(&db, "off")?, "down");
        }
        assert_eq!(
            db.query_row("SELECT sum(failures+shutdown) FROM managed_boot", [], |r| r
                .get::<_, i64>(0))?,
            0
        );
        Ok(())
    }
    #[test]
    fn hold_is_local_and_durable() -> Result<()> {
        let db = db()?;
        observe_change(&db, Some("0"), "1", true)?;
        transition(&db, "a", 1)?;
        hold(&db, "a", "recovery_timeout")?;
        transition(&db, "b", 1)?;
        running(&db, "b", 1)?;
        observe_change(&db, Some("1"), "2", true)?;
        assert_eq!(phase(&db, "a")?, "recovery_hold");
        assert_eq!(reason(&db, "a")?, "recovery_timeout");
        assert!(transition(&db, "a", 2).is_err());
        transition(&db, "b", 2)?;
        for op in ["up", "down"] {
            assert_eq!(gate("recovering", op).unwrap()["code"], "recovering");
        }
        assert_eq!(
            gate("recovery_hold", "up").unwrap()["code"],
            "recovery_hold"
        );
        assert!(gate("recovery_hold", "down").is_none());
        Ok(())
    }
    #[test]
    fn rollback_does_not_consume_claim() -> Result<()> {
        let db = db()?;
        observe_change(&db, Some("0"), "1", true)?;
        {
            let tx = db.unchecked_transaction()?;
            claim(&tx, "a", "0", "1", "a0", "a1")?;
            assert!(change_owner(&tx, "a", "wrong", "a0", "a1", 5, true).is_err());
        }
        transition(&db, "a", 1)?;
        Ok(())
    }
    #[test]
    fn only_verified_failures_count_once() -> Result<()> {
        assert!(!service_failure(&json!({"source":"main","kind":"killed"})));
        assert!(!service_failure(
            &json!({"source":"controller","kind":"exited","code":1})
        ));
        assert!(service_failure(
            &json!({"source":"main","kind":"exited","code":1})
        ));
        let db = db()?;
        for n in 0..3 {
            failed(&db, "a", &format!("a{n}"), &n.to_string())?;
            assert!(failed(&db, "a", &format!("a{n}"), &n.to_string()).is_err());
            if n < 2 {
                observe_change(&db, Some(&n.to_string()), &(n + 1).to_string(), true)?;
                transition(&db, "a", n + 1)?;
                running(&db, "a", n + 1)?;
            }
        }
        assert_eq!(phase(&db, "a")?, "recovery_hold");
        assert_eq!(reason(&db, "a")?, "failure_budget_exhausted");
        Ok(())
    }
    #[test]
    fn observed_stability_resets_only_current_owner() -> Result<()> {
        let db = db()?;
        failed(&db, "a", "a0", "0")?;
        observe_change(&db, Some("0"), "1", true)?;
        transition(&db, "a", 1)?;
        running(&db, "a", 1)?;
        let count = || {
            db.query_row(
                "SELECT failures FROM managed_boot WHERE generation='a'",
                [],
                |r| r.get::<_, u8>(0),
            )
        };
        stable(&db, "a", "a1", "1", 300009)?;
        stable(&db, "a", "a0", "0", 300011)?;
        assert_eq!(count()?, 1);
        stable(&db, "a", "a1", "1", 300010)?;
        assert_eq!(count()?, 0);
        Ok(())
    }

    #[test]
    fn never_confirm_a_held_down_until_absence() {
        for phase in [
            "running",
            "interrupted",
            "unknown",
            "quarantine",
            "requested",
            "held",
            "exited",
        ] {
            for old in [false, true] {
                assert_ne!(teardown(false, old, false, phase), Teardown::Finish);
                assert_eq!(teardown(true, true, false, phase), Teardown::Finish);
            }
        }
        assert_eq!(teardown(false, false, false, "running"), Teardown::Drain);
        assert_eq!(teardown(false, true, false, "running"), Teardown::Hold);
        assert_eq!(teardown(true, false, true, "exited"), Teardown::Finish);
    }

    #[test]
    fn interrupted_recovery_does_not_become_a_success() -> Result<()> {
        let db = db()?;
        observe_change(&db, Some("0"), "1", true)?;
        transition(&db, "a", 1)?;
        failed(&db, "a", "a1", "1")?;
        assert_eq!(phase(&db, "a")?, "recovery_hold");
        assert_eq!(reason(&db, "a")?, "service_failed");
        Ok(())
    }
}
