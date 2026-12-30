//! Local, controller-owned storage. Names are labels, never host paths.
use super::*;
use engine::Engine;
use rusqlite::params;
use serde::{Deserialize, Serialize};
use std::os::unix::fs::chown;

const MAX_VOLUMES: usize = 16;
pub const OWNER: u32 = 65532;

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Volume {
    pub name: String,
    pub id: String,
    pub device: u64,
    pub inode: u64,
    pub uid: u32,
}

fn root() -> PathBuf {
    Path::new(BASE).join("volumes")
}

pub fn valid(name: &str) -> bool {
    (1..=63).contains(&name.len())
        && name.as_bytes()[0].is_ascii_alphanumeric()
        && name
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"_-".contains(&b))
}

fn rejected() -> Value {
    json!({"outcome":"rejected","reason":"unknown or invalid volume"})
}

pub fn init(engine: &Engine) -> Result<()> {
    engine.db.execute_batch("CREATE TABLE IF NOT EXISTS volumes(
        name TEXT PRIMARY KEY NOT NULL, id TEXT UNIQUE NOT NULL, device INTEGER NOT NULL, inode INTEGER NOT NULL,uid INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS volume_population(
        name TEXT PRIMARY KEY REFERENCES volumes(name), id TEXT UNIQUE NOT NULL REFERENCES volumes(id)
    )")?;
    if !root().try_exists()? {
        ensure!(
            engine
                .db
                .query_row("SELECT count(*) FROM volumes", [], |r| r.get::<_, usize>(0))?
                == 0
        );
        fs::create_dir(root())?;
        fs::File::open(BASE)?.sync_all()?;
    }
    private(&root())
}

impl Volume {
    pub fn path(&self) -> PathBuf {
        root().join(&self.id)
    }
    pub fn verify(&self) -> Result<()> {
        ensure!(valid(&self.name) && token(&self.id));
        private(&root())?;
        let m = self.path().symlink_metadata()?;
        ensure!(
            m.is_dir()
                && m.dev() == self.device
                && m.ino() == self.inode
                && (1..=65532).contains(&self.uid)
                && m.uid() == self.uid
                && m.gid() == self.uid
                && m.mode() & 0o7777 == 0o700,
            "volume identity changed"
        );
        Ok(())
    }
    // Only the reviewed Alpine copy job can populate the volume.
    pub fn has_release(&self) -> Result<bool> {
        let mut found = false;
        for entry in fs::read_dir(self.path())? {
            let entry = entry?;
            ensure!(!found && entry.file_name() == "release");
            let m = entry.metadata()?;
            ensure!(
                m.is_file()
                    && m.mode() & 0o7022 == 0
                    && m.nlink() == 1
                    && m.uid() == OWNER
                    && m.gid() == OWNER
                    && m.len() == 7
                    && fs::read(entry.path())? == b"3.23.8\n"
            );
            found = true;
        }
        Ok(found)
    }
    pub fn has_count(&self) -> Result<bool> {
        self.verify()?;
        let mut found = false;
        for entry in fs::read_dir(self.path())? {
            let entry = entry?;
            let m = entry.metadata()?;
            ensure!(
                !found
                    && entry.file_name() == "count"
                    && m.is_file()
                    && m.nlink() == 1
                    && m.uid() == OWNER
                    && m.gid() == OWNER
                    && m.mode() & 0o7022 == 0
                    && m.len() == 8,
                "unknown counter data"
            );
            found = true;
        }
        Ok(found)
    }
    // Validate only while detached. Never follow a link or remove journal
    // files that might be needed for recovery.
    pub fn database(&self) -> Result<Option<String>> {
        self.verify()?;
        let mut found = None;
        for entry in fs::read_dir(self.path())? {
            let entry = entry?;
            let name = entry
                .file_name()
                .into_string()
                .map_err(|_| anyhow::anyhow!("invalid database name"))?;
            let m = entry.metadata()?;
            ensure!(
                found.is_none()
                    && name.strip_suffix(".db").is_some_and(valid)
                    && m.is_file()
                    && m.nlink() == 1
                    && m.dev() == self.device
                    && m.uid() == OWNER
                    && m.gid() == OWNER
                    && m.mode() & 0o7022 == 0
                    && (100..=64 << 20).contains(&m.len()),
                "unexpected volume contents"
            );
            let mut header = [0; 16];
            std::io::Read::read_exact(&mut fs::File::open(entry.path())?, &mut header)?;
            ensure!(&header == b"SQLite format 3\0", "unexpected file format");
            found = Some(name);
        }
        Ok(found)
    }
    fn view(&self) -> Value {
        json!({"outcome":"ok","name":self.name,"driver":"local","id":self.id})
    }
}

fn objects(engine: &Engine) -> Result<Vec<Volume>> {
    private(&root())?;
    let mut q = engine
        .db
        .prepare("SELECT name,id,device,inode,uid FROM volumes ORDER BY name LIMIT ?")?;
    let rows = q.query_map([MAX_VOLUMES + 1], |row| {
        Ok(Volume {
            name: row.get(0)?,
            id: row.get(1)?,
            device: row.get(2)?,
            inode: row.get(3)?,
            uid: row.get(4)?,
        })
    })?;
    let mut objects = vec![];
    for row in rows {
        let vol = row?;
        vol.verify()?;
        objects.push(vol);
    }
    // An interrupted change or a foreign entry must never be adopted.
    ensure!(
        objects.len() <= MAX_VOLUMES && fs::read_dir(root())?.count() == objects.len(),
        "incomplete volume registry"
    );
    Ok(objects)
}
// A durable pin precedes every seed copy. An incomplete copy remains
// operator-visible after controller loss, never eligible for attachment.
fn populating(engine: &Engine, name: &str) -> Result<bool> {
    Ok(engine.db.query_row(
        "SELECT EXISTS(SELECT 1 FROM volume_population WHERE name=?)",
        [name],
        |r| r.get(0),
    )?)
}

pub fn lookup(engine: &Engine, name: &str) -> Result<Option<Volume>> {
    ensure!(!populating(engine, name)?, "volume population incomplete");
    Ok(objects(engine)?.into_iter().find(|v| v.name == name))
}
pub fn list(engine: &Engine) -> Result<Value> {
    let mut items = vec![];
    let mut quarantined = vec![];
    for v in objects(engine)? {
        if populating(engine, &v.name)? {
            quarantined.push(json!({"id":v.id,"name":v.name,"reason":"incomplete population"}));
        } else {
            items.push(v.view());
        }
    }
    Ok(json!({"outcome":"ok","items":items,"quarantined":quarantined}))
}
pub fn inspect(engine: &Engine, name: &str) -> Result<Value> {
    if populating(engine, name)? {
        return Ok(json!({"outcome":"conflict","reason":"incomplete population"}));
    }
    Ok(lookup(engine, name)?
        .map(|v| v.view())
        .unwrap_or_else(rejected))
}

pub fn create(engine: &Engine, name: &str) -> Result<Value> {
    create_owned(engine, name, OWNER)
}
fn create_owned(engine: &Engine, name: &str, uid: u32) -> Result<Value> {
    ensure!((1..=65532).contains(&uid));
    if !valid(name) {
        return Ok(rejected());
    }
    if populating(engine, name)? {
        return Ok(json!({"outcome":"conflict","reason":"incomplete population"}));
    }
    let existing = objects(engine)?;
    if let Some(v) = existing.iter().find(|v| v.name == name) {
        return Ok(v.view());
    }
    if existing.len() == MAX_VOLUMES {
        return Ok(json!({"outcome":"conflict","reason":"volume limit"}));
    }
    ensure!(engine::fs2_available()? > 1 << 30, "low disk space");
    let id = fs::read_to_string("/proc/sys/kernel/random/uuid")?
        .trim()
        .replace('-', "");
    ensure!(token(&id));
    let path = root().join(&id);
    fs::create_dir(&path)?;
    chown(&path, Some(uid), Some(uid))?;
    let dir = fs::File::open(&path)?;
    dir.sync_all()?;
    fs::File::open(root())?.sync_all()?;
    let m = dir.metadata()?;
    let v = Volume {
        name: name.into(),
        id,
        device: m.dev(),
        inode: m.ino(),
        uid,
    };
    v.verify()?;
    engine.db.execute(
        "INSERT INTO volumes(name,id,device,inode,uid) VALUES(?,?,?,?,?)",
        params![v.name, v.id, v.device, v.inode, v.uid],
    )?;
    Ok(v.view())
}

pub fn for_service(engine: &Engine, project: &str, service: &str, name: &str) -> Result<Volume> {
    provision(engine, project, service, name, "sqlite", OWNER, None)
}
pub fn check_seed(path: &Path) -> Result<()> {
    let m = path.symlink_metadata()?;
    ensure!(m.is_dir() && m.uid() == 0 && m.mode() & 0o222 == 0);
    let mut bytes = 0;
    for (n, item) in fs::read_dir(path)?.enumerate() {
        let m = item?.path().symlink_metadata()?;
        ensure!(n < 64 && m.is_file() && m.uid() == 0 && m.mode() & 0o222 == 0);
        bytes += m.len();
        ensure!(bytes <= 1 << 20);
    }
    Ok(())
}
pub fn preflight(engine: &Engine, model: &api::OciProject) -> Result<()> {
    let current = objects(engine)?;
    let mut total = current.len();
    for job in &model.jobs {
        for (target, name) in &job.mounts {
            ensure!(!populating(engine, name)?, "incomplete population");
            if let Some(v) = current.iter().find(|v| v.name == *name) {
                ensure!(
                    v.uid == job.uid && owned(engine, v, &model.name, &job.name, target)?,
                    "foreign volume"
                );
            } else {
                total += 1;
            }
        }
    }
    ensure!(total <= MAX_VOLUMES, "volume quota");
    Ok(())
}
fn owned(engine: &Engine, v: &Volume, project: &str, service: &str, target: &str) -> Result<bool> {
    Ok(engine.db.query_row("SELECT EXISTS(SELECT 1 FROM oci_volumes WHERE id=? AND name=? AND project=? AND service=? AND target=?)",params![v.id,v.name,project,service,target],|r|r.get(0))?)
}
pub fn provision(
    engine: &Engine,
    project: &str,
    service: &str,
    name: &str,
    target: &str,
    uid: u32,
    seed: Option<&Path>,
) -> Result<Volume> {
    let tx = engine.db.unchecked_transaction()?;
    if lookup(engine, name)?.is_none() {
        let created = create_owned(engine, name, uid)?;
        let id = created["id"].as_str().context("cannot provision volume")?;
        let tx = if let Some(src) = seed {
            tx.execute(
                "INSERT INTO volume_population(name,id) VALUES(?,?)",
                params![name, id],
            )?;
            tx.commit()?;
            let dst = root().join(id);
            for entry in fs::read_dir(src)? {
                let entry = entry?;
                let path = dst.join(entry.file_name());
                fs::copy(entry.path(), &path)?;
                chown(&path, Some(uid), Some(uid))?;
                fs::set_permissions(&path, std::os::unix::fs::PermissionsExt::from_mode(0o600))?;
                fs::File::open(path)?.sync_all()?;
                checkpoint("seed")?;
            }
            fs::File::open(dst)?.sync_all()?;
            let tx = engine.db.unchecked_transaction()?;
            ensure!(
                tx.execute(
                    "DELETE FROM volume_population WHERE name=? AND id=?",
                    params![name, id]
                )? == 1
            );
            tx
        } else {
            tx
        };
        tx.execute(
            "INSERT INTO oci_volumes VALUES(?,?,?,?,?)",
            params![id, name, project, service, target],
        )?;
        tx.commit()?;
    } else {
        tx.commit()?;
    }
    let v = lookup(engine, name)?.context("missing volume")?;
    ensure!(
        v.uid == uid && owned(engine, &v, project, service, target)?,
        "foreign volume"
    );
    if target == "sqlite" {
        v.database()?;
    }
    Ok(v)
}

pub fn remove(engine: &Engine, name: &str, id: &str) -> Result<Value> {
    if populating(engine, name)? {
        return Ok(json!({"outcome":"conflict","reason":"incomplete population"}));
    }
    let Some(v) = lookup(engine, name)? else {
        return Ok(rejected());
    };
    if id != v.id {
        return Ok(json!({"outcome":"conflict","reason":"volume identity changed"}));
    }
    if engine.referenced(|i| {
        i.storage.as_ref().is_some_and(|a| a.references(&v))
            || i.mounts.as_ref().is_some_and(|a| a.references(&v))
    })? {
        return Ok(json!({"outcome":"conflict","reason":"volume in use"}));
    }
    v.verify()?;
    let public = hub::policy().is_some();
    let standalone = hub::policy().filter(|p| p.job_resources());
    let known = if let Some(approved) = standalone {
        if approved.job_target(name).is_none()
            || !engine.db.query_row(
                "SELECT EXISTS(SELECT 1 FROM standalone_attachments WHERE volume_id=?)",
                [id],
                |r| r.get::<_, bool>(0),
            )?
        {
            return Ok(rejected());
        }
        if engine.db.query_row(
            "SELECT EXISTS(SELECT 1 FROM standalone_attachments WHERE volume_id=? AND released=0)",
            [id],
            |r| r.get::<_, bool>(0),
        )? || fs::read_dir(v.path())?.next().is_some()
        {
            return Ok(json!({"outcome":"conflict","reason":"volume must be unused and empty"}));
        }
        None
    } else if public {
        if engine.db.query_row(
            "SELECT EXISTS(SELECT 1 FROM oci_volumes v JOIN oci_projects p USING(project)
             WHERE v.id=? AND p.phase!='down')",
            [id],
            |row| row.get::<_, bool>(0),
        )? {
            return Ok(json!({"outcome":"conflict","reason":"project still active"}));
        }
        if !engine.db.query_row(
            "SELECT EXISTS(SELECT 1 FROM oci_volumes WHERE id=? AND name=?)",
            params![v.id, name],
            |r| r.get::<_, bool>(0),
        )? {
            return Ok(rejected());
        }
        let target: String =
            engine
                .db
                .query_row("SELECT target FROM oci_volumes WHERE id=?", [id], |r| {
                    r.get(0)
                })?;
        if target == "sqlite" {
            let Ok(file) = v.database() else {
                return Ok(rejected());
            };
            file
        } else {
            if fs::read_dir(v.path())?.next().is_some() {
                return Ok(
                    json!({"outcome":"conflict","reason":"retire application data before removing the volume"}),
                );
            }
            None
        }
    } else if engine.owns_volume(&v.id)? {
        ensure!(engine.project_down()?, "project owns volume");
        v.has_count()?.then_some("count".into())
    } else {
        v.has_release()?.then_some("release".into())
    };
    if let Some(file) = known {
        fs::remove_file(v.path().join(file))?;
        fs::File::open(v.path())?.sync_all()?;
    }
    // Never recursively remove unknown contents.
    fs::remove_dir(v.path())?;
    fs::File::open(root())?.sync_all()?;
    let tx = engine.db.unchecked_transaction()?;
    if public && standalone.is_none() {
        ensure!(tx.execute("DELETE FROM oci_volumes WHERE id=?", [id])? == 1);
    }
    ensure!(
        tx.execute(
            "DELETE FROM volumes WHERE name=? AND id=?",
            params![name, id]
        )? == 1
    );
    tx.commit()?;
    Ok(json!({"outcome":"ok","name":name,"id":id,"removed":true}))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn scoped_labels_only() {
        for name in ["counter_data", "v1", "a-b", &"z".repeat(63)] {
            assert!(valid(name));
        }
        for name in [
            "",
            "..",
            "../etc",
            "_bad",
            "a/b",
            "a:b",
            "A",
            "a\n",
            &"x".repeat(64),
        ] {
            assert!(!valid(name));
        }
    }
}
