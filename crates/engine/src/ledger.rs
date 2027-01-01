//! Installation-local ledger compatibility and conservative boot observations.
//! The controller lock must be held before entering these functions.
use super::*;
use rusqlite::{params, Connection, OpenFlags, OptionalExtension, TransactionBehavior};

const APPLICATION: i64 = 0x534b464c;
const VERSION: i64 = 2;
const BOOT_TABLE: &str = "CREATE TABLE IF NOT EXISTS controller_boot(
 singleton INTEGER PRIMARY KEY CHECK(singleton=1),boot TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS recovery_review(
 generation TEXT PRIMARY KEY REFERENCES oci_projects(generation),
 prior_phase TEXT NOT NULL,reason TEXT NOT NULL,boot TEXT NOT NULL);";

fn version(db: &Connection) -> Result<i64> {
    let id: i64 = db.pragma_query_value(None, "application_id", |r| r.get(0))?;
    ensure!(id == APPLICATION, "foreign or unversioned ledger");
    Ok(db.pragma_query_value(None, "user_version", |r| r.get(0))?)
}

fn verify(db: &Connection) -> Result<()> {
    let result: String = db.query_row("PRAGMA integrity_check", [], |r| r.get(0))?;
    ensure!(
        result == "ok" && !db.prepare("PRAGMA foreign_key_check")?.exists([])?,
        "ledger integrity failure"
    );
    Ok(())
}

fn readonly(path: &Path) -> Result<Connection> {
    let m = path.symlink_metadata()?;
    ensure!(
        m.is_file()
            && m.nlink() == 1
            && m.uid() == unsafe { libc::geteuid() }
            && m.mode() & 0o077 == 0,
        "unsafe ledger file"
    );
    Ok(Connection::open_with_flags(
        path,
        OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )?)
}

pub fn preflight(base: &Path) -> Result<bool> {
    let path = base.join("ledger.db");
    match path.symlink_metadata() {
        Ok(_) => {
            let db = readonly(&path)?;
            ensure!(version(&db)? == VERSION, "unsupported ledger schema");
            verify(&db)?;
            Ok(false)
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
            ensure!(
                !base.join("identity").try_exists()?,
                "incomplete installation"
            );
            Ok(true)
        }
        Err(e) => Err(e.into()),
    }
}

// Version one is the explicit versioned baseline of this installation.
// Earlier experimental installations do not have this application ID.
pub fn migrate(base: &Path, profile: &str) -> Result<()> {
    use std::os::unix::fs::OpenOptionsExt;
    let path = base.join("ledger.db");
    let prior = readonly(&path)?;
    ensure!(version(&prior)? == 1, "migration requires schema one");
    verify(&prior)?;
    ensure!(
        prior.query_row("SELECT profile FROM meta", [], |r| r.get::<_, String>(0))? == profile,
        "deployment mismatch"
    );
    ensure!(prior.pragma_query_value(None, "journal_mode", |r| r.get::<_, String>(0))? == "delete");
    drop(prior);
    let mut db = Connection::open_with_flags(&path, OpenFlags::SQLITE_OPEN_READ_WRITE)?;
    let tx = db.transaction_with_behavior(TransactionBehavior::Exclusive)?;
    ensure!(version(&tx)? == 1);
    ensure!(!tx
        .prepare("SELECT 1 FROM oci_projects WHERE phase!='down'")?
        .exists([])?);
    ensure!(!tx
        .prepare(
            "SELECT 1 FROM attempts WHERE resolved=0 OR json_extract(progress,'$.clean') IS NOT 1"
        )?
        .exists([])?);
    let saved = base.join("ledger.v1.backup");
    let mut out = fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .mode(0o600)
        .open(&saved)?;
    let mut input = fs::File::open(&path)?;
    let size = input.metadata()?.len();
    ensure!(size <= (128 << 20) && std::io::copy(&mut input, &mut out)? == size);
    out.sync_all()?;
    fs::File::open(base)?.sync_all()?;
    let backup = readonly(&saved)?;
    ensure!(version(&backup)? == 1);
    verify(&backup)?;
    ensure!(digest(fs::read(&saved)?) == digest(fs::read(&path)?));
    tx.execute_batch(BOOT_TABLE)?;
    tx.pragma_update(None, "user_version", VERSION)?;
    verify(&tx)?;
    tx.commit()?;
    ensure!(version(&db)? == VERSION);
    Ok(())
}

pub fn observe(db: &Connection, fresh: bool, boot: &str) -> Result<Option<String>> {
    let tx = db.unchecked_transaction()?;
    if fresh {
        tx.pragma_update(None, "application_id", APPLICATION)?;
        tx.pragma_update(None, "user_version", VERSION)?;
        tx.execute_batch(BOOT_TABLE)?;
    }
    ensure!(version(&tx)? == VERSION);
    let prior = tx
        .query_row(
            "SELECT boot FROM controller_boot WHERE singleton=1 AND boot!=?",
            [boot],
            |r| r.get::<_, String>(0),
        )
        .optional()?;
    if prior.is_some() {
        tx.execute("INSERT OR REPLACE INTO recovery_review SELECT generation,phase,'boot changed, ownership review required',? FROM oci_projects WHERE phase NOT IN ('down','stopped','failed')",[boot])?;
        tx.execute_batch("UPDATE oci_projects SET phase='recovery',deadline=0 WHERE phase NOT IN ('down','stopped','failed');
            UPDATE compose_receipts SET outcome='failed' WHERE outcome='pending' AND generation IN (SELECT generation FROM oci_projects WHERE phase='recovery');
            UPDATE oci_changes SET phase='interrupted' WHERE phase IN ('planned','stopping','starting') AND generation IN (SELECT generation FROM oci_projects WHERE phase='recovery');")?;
    }
    tx.execute(
        "INSERT OR REPLACE INTO controller_boot VALUES(1,?)",
        params![boot],
    )?;
    tx.commit()?;
    Ok(prior)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::{DirBuilderExt, PermissionsExt};
    struct Temp(PathBuf);
    impl Drop for Temp {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }
    fn directory() -> Result<Temp> {
        let id = fs::read_to_string("/proc/sys/kernel/random/uuid")?;
        let dir = env::temp_dir().join(format!("skifflet-ledger-{}", id.trim()));
        fs::DirBuilder::new().mode(0o700).create(&dir)?;
        Ok(Temp(dir))
    }
    fn baseline(path: &Path) -> Result<Connection> {
        let db = Connection::open(path)?;
        fs::set_permissions(path, fs::Permissions::from_mode(0o600))?;
        db.execute_batch(
            "CREATE TABLE meta(profile TEXT PRIMARY KEY);
        INSERT INTO meta VALUES('sandbox');
        CREATE TABLE oci_projects(generation TEXT PRIMARY KEY,phase TEXT,deadline INTEGER);
        CREATE TABLE attempts(resolved INTEGER,progress TEXT);
        CREATE TABLE compose_receipts(generation TEXT,outcome TEXT);
        CREATE TABLE oci_changes(generation TEXT,phase TEXT);
        INSERT INTO attempts VALUES(1,'{\"clean\":true}');
        INSERT INTO oci_projects VALUES('job','down',100);",
        )?;
        db.pragma_update(None, "application_id", APPLICATION)?;
        db.pragma_update(None, "user_version", 1)?;
        Ok(db)
    }
    #[test]
    fn migrate_quiescent_copy_and_restore() -> Result<()> {
        let Temp(ref dir) = directory()?;
        let path = dir.join("ledger.db");
        let db = baseline(&path)?;
        db.execute("UPDATE oci_projects SET phase='running'", [])?;
        assert!(migrate(dir, "sandbox").is_err());
        assert!(!dir.join("ledger.v1.backup").exists());
        db.execute("UPDATE oci_projects SET phase='down'", [])?;
        drop(db);
        let original = fs::read(&path)?;
        assert!(migrate(dir, "other").is_err());
        migrate(dir, "sandbox")?;
        assert!(!preflight(dir)?);
        let restored = dir.join("restored.db");
        fs::copy(dir.join("ledger.v1.backup"), &restored)?;
        let saved = readonly(&restored)?;
        verify(&saved)?;
        assert_eq!(version(&saved)?, 1);
        assert_eq!(fs::read(restored)?, original);
        Ok(())
    }

    #[test]
    fn unknown_versions_are_read_only_failures() -> Result<()> {
        let Temp(ref dir) = directory()?;
        let path = dir.join("ledger.db");
        let db = baseline(&path)?;
        for version in [0, VERSION + 1] {
            db.pragma_update(None, "user_version", version)?;
            let before = fs::read(&path)?;
            assert!(preflight(dir).is_err() && migrate(dir, "sandbox").is_err());
            assert_eq!(before, fs::read(&path)?);
        }
        Ok(())
    }

    #[test]
    fn boot_change_invalidates_pending_work_and_preserves_manual_stop() -> Result<()> {
        let Temp(ref dir) = directory()?;
        let db = baseline(&dir.join("ledger.db"))?;
        observe(&db, true, "a")?;
        db.execute_batch(
            "UPDATE oci_projects SET phase='updating';
            INSERT INTO oci_projects VALUES('manual','stopped',0);
            INSERT INTO compose_receipts VALUES('job','pending');
            INSERT INTO oci_changes VALUES('job','starting');",
        )?;
        observe(&db, false, "a")?;
        assert_eq!(
            db.query_row(
                "SELECT phase FROM oci_projects WHERE generation='job'",
                [],
                |r| r.get::<_, String>(0)
            )?,
            "updating"
        );
        observe(&db, false, "b")?;
        observe(&db, false, "b")?;
        for check in [
            "SELECT 1 FROM oci_projects WHERE phase='recovery' AND deadline=0",
            "SELECT 1 FROM oci_projects WHERE generation='manual' AND phase='stopped'",
            "SELECT 1 FROM recovery_review WHERE prior_phase='updating' AND boot='b'",
            "SELECT 1 FROM compose_receipts WHERE outcome='failed'",
            "SELECT 1 FROM oci_changes WHERE phase='interrupted'",
        ] {
            assert!(db.prepare(check)?.exists([])?);
        }
        Ok(())
    }
}
