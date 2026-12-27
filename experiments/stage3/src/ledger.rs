//! A single durable result and a separately retryable cleanup for the bound creation.
use anyhow::{bail, ensure, Result};
use rusqlite::{params, Connection, OptionalExtension};
use skifflet_stage2::store::{Binding, Intent};
use std::collections::BTreeMap;

pub fn init(db: &Connection) -> Result<()> {
    db.execute_batch("
        BEGIN IMMEDIATE;
        CREATE TABLE recovery(
            id INTEGER PRIMARY KEY REFERENCES creation(id),
            state TEXT NOT NULL CHECK(state IN ('pending','unknown','quarantined','recorded','cleaning','done')));
        CREATE TABLE outcome(
            id INTEGER PRIMARY KEY REFERENCES creation(id),
            receipt TEXT NOT NULL DEFAULT (lower(hex(randomblob(16)))),
            code INTEGER NOT NULL, evidence TEXT NOT NULL);
        INSERT INTO recovery VALUES(1,'pending');
        COMMIT;")?;
    Ok(())
}

pub fn state(db: &Connection) -> Result<String> {
    Ok(
        db.query_row("SELECT state FROM recovery WHERE id=1", [], |row| {
            row.get(0)
        })?,
    )
}

pub fn transition(db: &Connection, from: &str, to: &str) -> Result<()> {
    ensure!(
        db.execute(
            "UPDATE recovery SET state=? WHERE id=1 AND state=?",
            params![to, from]
        )? == 1,
        "unexpected recovery state"
    );
    Ok(())
}

pub fn fields(body: &str) -> Result<BTreeMap<&str, &str>> {
    let mut map = BTreeMap::new();
    for line in body.lines() {
        let Some((key, value)) = line.split_once('=') else {
            bail!("incomplete record")
        };
        ensure!(
            !value.is_empty() && map.insert(key, value).is_none(),
            "duplicate or empty field"
        );
    }
    Ok(map)
}

fn result(body: &str, req: &Intent, binding: &Binding) -> Result<u8> {
    let m = fields(body)?;
    let writer = format!("0::/skifflet.slice/{}/.control", req.unit);
    ensure!(
        m.len() == 7
            && m.get("invocation") == Some(&req.invocation.as_str())
            && m.get("manager") == Some(&binding.manager.as_str())
            && m.get("boot") == Some(&req.boot.as_str())
            && m.get("writer") == Some(&writer.as_str())
            && m.get("kind") == Some(&"exited"),
        "unattributable result"
    );
    // Use the independently published exit status. The requested case is never the answer.
    let status = m
        .get("status")
        .ok_or_else(|| anyhow::anyhow!("missing status"))?;
    let code: u8 = status.parse()?;
    let kind = if code == 0 { "success" } else { "exit-code" };
    ensure!(
        m.get("result") == Some(&kind) && code.to_string() == *status,
        "inconsistent exit"
    );
    Ok(code)
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Fault {
    None,
    BeforeCommit,
    AfterCommit,
    BeforeDelete,
    AfterDelete,
}

pub fn crash() -> ! {
    unsafe {
        libc::kill(libc::getpid(), libc::SIGKILL);
    }
    std::process::abort()
}

pub fn import(
    db: &mut Connection,
    req: &Intent,
    binding: &Binding,
    body: Option<&str>,
    fault: Fault,
) -> Result<String> {
    let tx = db.transaction()?;
    let previous = state(&tx)?;
    if previous == "quarantined" {
        return Ok(previous);
    }
    let existing: Option<(u8, String)> = tx
        .query_row("SELECT code,evidence FROM outcome WHERE id=1", [], |r| {
            Ok((r.get(0)?, r.get(1)?))
        })
        .optional()?;
    let fresh = matches!(previous.as_str(), "pending" | "unknown");
    ensure!(fresh == existing.is_none(), "inconsistent ledger");
    let next = match body {
        None if fresh => "unknown",
        None => &previous,
        Some(raw) => match result(raw, req, binding) {
            Err(_) => "quarantined",
            Ok(code) if fresh => {
                tx.execute(
                    "INSERT INTO outcome(id,code,evidence) VALUES(1,?,?)",
                    params![code, raw],
                )?;
                "recorded"
            }
            Ok(code)
                if existing
                    .as_ref()
                    .is_some_and(|(c, s)| *c == code && s == raw) =>
            {
                &previous
            }
            Ok(_) => "quarantined",
        },
    };
    if next != previous {
        transition(&tx, &previous, next)?;
    }
    if fault == Fault::BeforeCommit {
        ensure!(fresh && next == "recorded", "fault requires fresh import");
        tx.cache_flush()?;
        crash();
    }
    tx.commit()?;
    if fault == Fault::AfterCommit {
        ensure!(
            fresh && next == "recorded",
            "fault requires committed import"
        );
        crash();
    }
    Ok(next.to_owned())
}

#[cfg(test)]
mod tests {
    use super::*;
    const VALID:&str="invocation=i\nmanager=m\nboot=b\nwriter=0::/skifflet.slice/u/.control\nresult=exit-code\nkind=exited\nstatus=42\n";
    fn setup() -> Result<(Connection, Intent, Binding)> {
        let db = Connection::open_in_memory()?;
        db.execute_batch(
            "CREATE TABLE creation(id INTEGER PRIMARY KEY); INSERT INTO creation VALUES(1);",
        )?;
        init(&db)?;
        let req = Intent {
            run: "r".into(),
            service: Default::default(),
            revision: "v".into(),
            workload: "w".into(),
            invocation: "i".into(),
            reserved_instance: "a".into(),
            unit: "u".into(),
            boot: "b".into(),
            config: "c".into(),
            binary: "l".into(),
            fixture: "f".into(),
        };
        let live = Binding {
            manager: "m".into(),
            pid: 22,
            start: "1".into(),
            cgroup: "g".into(),
        };
        Ok((db, req, live))
    }
    #[test]
    fn absent_evidence_can_arrive_late_but_cannot_invent_an_exit() -> Result<()> {
        let (mut db, r, b) = setup()?;
        assert_eq!(import(&mut db, &r, &b, None, Fault::None)?, "unknown");
        assert_eq!(
            db.query_row("SELECT count(*) FROM outcome", [], |r| r.get::<_, u32>(0))?,
            0
        );
        assert_eq!(
            import(&mut db, &r, &b, Some(VALID), Fault::None)?,
            "recorded"
        );
        Ok(())
    }
    #[test]
    fn invalid_evidence_blocks_import_and_stays_quarantined() -> Result<()> {
        for bad in [
            VALID.replace("boot=b", "boot=c"),
            VALID.replace("manager=m", "manager=n"),
            VALID.replace("invocation=i", "invocation=j"),
            VALID.replace(".control", "workload"),
            VALID.replace("status=42", "status=0"),
            VALID.replace("exited", "killed"),
            VALID.replace("42", "256"),
            VALID.replace("42", ""),
            format!("{VALID}status=42\n"),
        ] {
            let (mut db, r, b) = setup()?;
            for body in [&*bad, VALID] {
                assert_eq!(
                    import(&mut db, &r, &b, Some(body), Fault::None)?,
                    "quarantined"
                );
            }
            assert_eq!(
                db.query_row("SELECT count(*) FROM outcome", [], |r| r.get::<_, u32>(0))?,
                0
            );
        }
        Ok(())
    }
    #[test]
    fn replay_preserves_receipt_and_conflict_preserves_original() -> Result<()> {
        let (mut db, r, b) = setup()?;
        let row = |db: &Connection| {
            db.query_row("SELECT receipt,code FROM outcome", [], |r| {
                Ok((r.get::<_, String>(0)?, r.get::<_, u8>(1)?))
            })
        };
        import(&mut db, &r, &b, Some(VALID), Fault::None)?;
        let first = row(&db)?;
        assert_eq!(first.1, 42);
        for s in ["recorded", "cleaning", "done"] {
            let prev = state(&db)?;
            transition(&db, &prev, s)?;
            assert_eq!(import(&mut db, &r, &b, Some(VALID), Fault::None)?, s);
            assert_eq!(row(&db)?, first);
        }
        assert_eq!(
            import(
                &mut db,
                &r,
                &b,
                Some(&VALID.replace("42", "7")),
                Fault::None
            )?,
            "quarantined"
        );
        assert_eq!(row(&db)?, first);
        Ok(())
    }
}
