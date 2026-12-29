//! One immutable directory per pinned manifest. Only the controller publishes it.
use super::*;
use std::collections::BTreeMap;
use std::os::unix::fs::{lchown, PermissionsExt};
use std::process::{Child, Command, Stdio};

const UID: u32 = 65531;
const WORKER: &str = "/opt/skifflet-v020d2/prepare.py";
const OFFLINE: &str = "/opt/skifflet-v020d2/blobs";

pub fn resolve(reference: &str) -> Option<&'static str> {
    profile::NAMES.into_iter().find(|name| {
        reference == *name
            || profile::revision(name).is_ok_and(|pin| reference == format!("{name}@{pin}"))
    })
}

fn store() -> PathBuf {
    Path::new(BASE).join("images")
}
pub fn location(name: &str) -> Result<PathBuf> {
    Ok(store().join(profile::pin(name, "manifest")?))
}

fn blob(path: &Path, key: &str, size: u64) -> Result<Vec<u8>> {
    ensure!(
        key.len() == 64
            && key.bytes().all(|b| b.is_ascii_hexdigit())
            && (1..=5 << 20).contains(&size)
    );
    let file = path.join(key);
    let m = file.symlink_metadata()?;
    ensure!(m.is_file() && m.uid() == 0 && m.mode() & 0o777 == 0o400 && m.len() == size);
    let data = fs::read(file)?;
    ensure!(digest(&data) == key, "blob integrity");
    Ok(data)
}

fn validate(path: &Path, name: &str) -> Result<String> {
    private(path)?;
    let pin = profile::pin(name, "manifest")?;
    let pins: Value = serde_json::from_str(include_str!("../images.json"))?;
    let manifest: Value = serde_json::from_slice(&blob(
        path,
        &pin,
        pins[name]["size"].as_u64().context("size")?,
    )?)?;
    // The exact pinned manifest authenticates both descriptors. The unprivileged
    // worker checks the diff ID. The controller independently checks the final tree.
    for desc in [&manifest["config"], &manifest["layers"][0]] {
        let key = desc["digest"]
            .as_str()
            .and_then(|x| x.strip_prefix("sha256:"))
            .context("descriptor")?;
        blob(path, key, desc["size"].as_u64().context("size")?)?;
    }
    ensure!(fs::read_dir(path)?.count() == 4);
    profile::verify(&path.join("rootfs"), name, None, false)
}

pub fn cached(name: &str) -> Result<Option<String>> {
    let path = location(name)?;
    match path.symlink_metadata() {
        Ok(_) => validate(&path, name).map(Some),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e.into()),
    }
}

// The worker has exited. Its single-use directory is below the controller's
// private parent. Never traverse a symlink or take ownership of an external inode.
fn seal(path: &Path, depth: usize, budget: &mut usize) -> Result<()> {
    ensure!(depth <= 33 && *budget > 0);
    *budget -= 1;
    let m = path.symlink_metadata()?;
    ensure!(m.uid() == UID && m.gid() == UID);
    ensure!(m.is_dir() || ((m.is_file() || m.is_symlink()) && m.nlink() == 1));
    lchown(path, Some(0), Some(0))?;
    if m.is_symlink() {
        return Ok(());
    }
    if m.is_dir() {
        for child in fs::read_dir(path)? {
            seal(&child?.path(), depth + 1, budget)?;
        }
    } else if depth == 1 {
        fs::set_permissions(path, fs::Permissions::from_mode(0o400))?;
    }
    fs::File::open(path)?.sync_all()?;
    Ok(())
}

fn commit(stage: &Path, name: &str) -> Result<()> {
    let dest = location(name)?;
    seal(stage, 0, &mut 1040)?;
    validate(stage, name)?;
    ensure!(!dest.try_exists()?);
    fs::rename(stage, dest)?;
    fs::File::open(store())?.sync_all()?;
    Ok(())
}

struct Job {
    id: String,
    child: Option<Child>,
    stage: PathBuf,
    failed: bool,
}

#[derive(Default)]
pub struct Pulls {
    jobs: BTreeMap<String, Job>,
}

impl Pulls {
    pub fn new() -> Result<Self> {
        if !store().try_exists()? {
            fs::create_dir(store())?;
            fs::File::open(BASE)?.sync_all()?;
        }
        private(&store())?;
        Ok(Self::default())
    }

    pub fn tick(&mut self) {
        for (name, job) in &mut self.jobs {
            let Some(child) = job.child.as_mut() else {
                continue;
            };
            let status = match child.try_wait() {
                Ok(Some(s)) => s,
                Ok(None) => continue,
                Err(e) => {
                    eprintln!("worker wait: {e}");
                    continue;
                }
            };
            job.child = None;
            job.failed = !status.success() || commit(&job.stage, name).is_err();
            if job.failed {
                eprintln!("image preparation failed for {name}");
                let _ = fs::remove_dir_all(&job.stage);
            }
        }
    }

    pub fn request(&mut self, reference: &str, poll: Option<&str>) -> Result<Value> {
        let Some(name) = resolve(reference) else {
            return Ok(json!({"outcome":"rejected","reason":"unreviewed reference"}));
        };
        let digest = profile::revision(name)?;
        if poll.is_some() && !self.jobs.contains_key(name) {
            return Ok(json!({"outcome":"unknown","reason":"pull session lost, inspect images"}));
        }
        if let Some(job) = self.jobs.get(name) {
            if poll.is_some_and(|id| id != job.id) {
                return Ok(json!({"outcome":"unknown","reason":"pull replaced"}));
            }
            if job.child.is_some() {
                return Ok(json!({"outcome":"pending","pull":job.id,"image":name,"digest":digest}));
            }
            if poll.is_some() && job.failed {
                return Ok(json!({"outcome":"unavailable","reason":"image preparation failed"}));
            }
        }
        if cached(name)?.is_some() {
            return Ok(
                json!({"outcome":"ok","image":name,"digest":digest,"cached":poll.is_none()}),
            );
        }
        if poll.is_some() {
            return Ok(json!({"outcome":"unknown","reason":"pull interrupted"}));
        }
        // No tag, URL, environment, credential or filesystem path comes from a client.
        ensure!(
            engine::fs2_available()? > (1 << 30) + (64 << 20),
            "low disk space"
        );
        let id = fs::read_to_string("/proc/sys/kernel/random/uuid")?
            .trim()
            .replace('-', "");
        let stage = store().join(format!(".pull-{id}"));
        fs::create_dir(&stage)?;
        lchown(&stage, Some(UID), Some(UID))?;
        let mut cmd = Command::new("/usr/bin/timeout");
        cmd.current_dir(&stage)
            .env_clear()
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .args([
                "-k",
                "2",
                "90",
                "/usr/bin/setpriv",
                "--reuid=65531",
                "--regid=65531",
                "--clear-groups",
                "--no-new-privs",
                "/usr/bin/python3",
                "-IB",
                WORKER,
                "--worker",
                name,
            ]);
        if env::var_os("SKIFFLET_OFFLINE").as_deref() == Some(std::ffi::OsStr::new("1")) {
            cmd.args(["--offline", OFFLINE]);
        }
        let child = cmd.spawn().inspect_err(|_| {
            let _ = fs::remove_dir(&stage);
        })?;
        self.jobs.insert(
            name.to_owned(),
            Job {
                id: id.clone(),
                child: Some(child),
                stage,
                failed: false,
            },
        );
        Ok(json!({"outcome":"pending","pull":id,"image":name,"digest":digest}))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn reviewed_references_only() {
        assert_eq!(resolve("alpine"), Some("alpine"));
        let pin = profile::revision("alpine").unwrap();
        assert_eq!(resolve(&format!("alpine@{pin}")), Some("alpine"));
        for name in [
            "../alpine",
            "alpine:latest",
            "alpine-id",
            "example.org/alpine",
            "alpine@sha256:123",
            &format!("hello-world@{pin}"),
        ] {
            assert!(resolve(name).is_none());
        }
    }
}
