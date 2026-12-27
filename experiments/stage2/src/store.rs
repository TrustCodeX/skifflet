//! One replica per experiment. Recovery can never create an intent or a binding.
use anyhow::{ensure, Result};
use rusqlite::{params, Connection, OpenFlags};
use serde::{Deserialize, Serialize};
use std::{fs::File, path::Path, time::Duration};

#[derive(Debug, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Intent {
    pub run: String,
    pub service: [String; 4],
    pub revision: String,
    pub workload: String,
    pub invocation: String,
    pub reserved_instance: String,
    pub unit: String,
    pub boot: String,
    pub config: String,
    pub binary: String,
    pub fixture: String,
}

#[derive(Debug, Serialize, Deserialize, PartialEq)]
pub struct Binding {
    pub manager: String,
    pub pid: i32,
    pub start: String,
    pub cgroup: String,
}

pub struct Store(Connection);
impl Store {
    pub fn into_connection(self) -> Connection {
        self.0
    }

    pub fn open(path: &Path, new: bool, intent: &Intent) -> Result<Self> {
        if new {
            File::create_new(path)?.sync_all()?;
        }
        let mut db = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_WRITE)?;
        db.busy_timeout(Duration::from_millis(500))?;
        db.execute_batch(
            "PRAGMA foreign_keys=ON; PRAGMA synchronous=EXTRA; PRAGMA journal_mode=DELETE;",
        )?;
        let mode: String = db.query_row("PRAGMA journal_mode", [], |r| r.get(0))?;
        let sync: i32 = db.query_row("PRAGMA synchronous", [], |r| r.get(0))?;
        let fk: i32 = db.query_row("PRAGMA foreign_keys", [], |r| r.get(0))?;
        ensure!(mode == "delete" && sync == 3 && fk == 1, "SQLite policy");
        if new {
            let tx = db.transaction()?;
            tx.execute_batch("
                CREATE TABLE request(id INTEGER PRIMARY KEY CHECK(id=1), intent TEXT NOT NULL);
                CREATE TABLE creation(id INTEGER PRIMARY KEY REFERENCES request(id),
                    instance TEXT NOT NULL, binding TEXT NOT NULL);
                CREATE TABLE observation(generation INTEGER PRIMARY KEY, controller TEXT UNIQUE NOT NULL,
                    pid INTEGER NOT NULL, creation_id INTEGER NOT NULL REFERENCES creation(id));
            ")?;
            tx.execute(
                "INSERT INTO request VALUES(1, ?)",
                [serde_json::to_string(intent)?],
            )?;
            tx.commit()?;
            File::open(path.parent().unwrap())?.sync_all()?;
        }
        let stored: String =
            db.query_row("SELECT intent FROM request WHERE id=1", [], |r| r.get(0))?;
        ensure!(
            serde_json::from_str::<Intent>(&stored)? == *intent,
            "intent conflict"
        );
        Ok(Self(db))
    }

    pub fn observe(
        &mut self,
        new: bool,
        instance: &str,
        binding: &Binding,
        controller: &str,
    ) -> Result<()> {
        let tx = self.0.transaction()?;
        if new {
            tx.execute(
                "INSERT INTO creation VALUES(1, ?, ?)",
                params![instance, serde_json::to_string(binding)?],
            )?;
        }
        let (id, stored): (String, String) = tx.query_row(
            "SELECT instance, binding FROM creation WHERE id=1",
            [],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )?;
        ensure!(
            id == instance && serde_json::from_str::<Binding>(&stored)? == *binding,
            "live identity conflicts with original creation"
        );
        tx.execute(
            "INSERT INTO observation(controller,pid,creation_id) VALUES(?,?,1)",
            params![controller, std::process::id()],
        )?;
        tx.commit()?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn retries_and_identity_drift_cannot_create_a_second_binding() -> Result<()> {
        let dir = std::env::temp_dir().join(format!("stage2-{}", std::process::id()));
        std::fs::create_dir(&dir)?;
        let path = dir.join("db");
        let mut intent = Intent {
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
        let mut live = Binding {
            manager: "m".into(),
            pid: 123,
            start: "456".into(),
            cgroup: "g".into(),
        };
        assert!(Store::open(&path, false, &intent).is_err());
        let mut db = Store::open(&path, true, &intent)?;
        assert!(Store::open(&path, true, &intent).is_err());
        assert!(db.observe(false, "a", &live, "first").is_err());
        db.observe(true, "a", &live, "first")?;
        drop(db);
        let mut db = Store::open(&path, false, &intent)?;
        db.observe(false, "a", &live, "second")?;
        assert!(db.observe(false, "a", &live, "second").is_err());
        assert!(db.observe(false, "other", &live, "third").is_err());
        live.start = "789".into();
        assert!(db.observe(false, "a", &live, "third").is_err());
        live.start = "456".into();
        live.manager = "another".into();
        assert!(db.observe(false, "a", &live, "third").is_err());
        let n: i64 =
            db.0.query_row("SELECT count(*) FROM observation", [], |r| r.get(0))?;
        assert_eq!(n, 2);
        drop(db);
        intent.boot = "other".into();
        assert!(Store::open(&path, false, &intent).is_err());
        std::fs::remove_file(path)?;
        std::fs::remove_dir(dir)?;
        Ok(())
    }
}
