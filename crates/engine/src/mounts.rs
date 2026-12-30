//! Attachment identities live in the intent. Only the controller allocates
//! resources. A retry clones the plan and revalidates the original sources.
use super::*;
mod layer;
pub use layer::{output_identity, supported};
mod secret;
use engine::Engine;
pub use secret::Secret;
use serde::{Deserialize, Serialize};
use std::{
    collections::BTreeMap,
    os::unix::fs::{chown, PermissionsExt},
};
use volume::Volume;

const INPUT: &str = "/srv/skifflet-v0160/input";

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
struct Identity {
    device: u64,
    inode: u64,
}
impl Identity {
    fn new(m: &fs::Metadata) -> Self {
        Self {
            device: m.dev(),
            inode: m.ino(),
        }
    }
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct Input {
    dir: Identity,
    file: Identity,
    hash: String,
    name: String,
}
impl Input {
    pub fn pin() -> Result<Self> {
        let path = Path::new(INPUT);
        for parent in path.ancestors() {
            let m = parent.symlink_metadata()?;
            ensure!(
                m.is_dir() && m.uid() == 0 && m.gid() == 0 && m.mode() & 0o7022 == 0,
                "untrusted input directory"
            );
        }
        let dir = path.symlink_metadata()?;
        ensure!(dir.mode() & 0o777 == 0o555);
        let mut entries = fs::read_dir(path)?;
        let file = entries.next().context("empty input")??.path();
        ensure!(entries.next().is_none());
        let name = file
            .file_name()
            .and_then(|s| s.to_str())
            .context("invalid input name")?;
        ensure!(
            name.len() <= 64
                && !name.starts_with('.')
                && name
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b".-_".contains(&b))
        );
        let m = file.symlink_metadata()?;
        ensure!(
            m.is_file()
                && m.nlink() == 1
                && m.dev() == dir.dev()
                && m.uid() == 0
                && m.gid() == 0
                && m.mode() & 0o7777 == 0o444
                && (1..=4096).contains(&m.len())
        );
        let hash = digest(fs::read(&file)?);
        ensure!(
            hub::policy().and_then(|p| p.input_digest.as_ref()) == Some(&hash),
            "input digest mismatch"
        );
        Ok(Self {
            dir: Identity::new(&dir),
            file: Identity::new(&m),
            hash,
            name: name.to_owned(),
        })
    }
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
struct Work {
    id: String,
    identity: Identity,
}
impl Work {
    fn path(&self) -> PathBuf {
        Path::new(BASE).join(format!("work-{}", self.id))
    }
    fn allocate(id: &str, uid: u32) -> Result<Self> {
        ensure!(token(id));
        let path = Path::new(BASE).join(format!("work-{id}"));
        fs::create_dir(&path)?;
        chown(&path, Some(uid), Some(uid))?;
        fs::set_permissions(&path, fs::Permissions::from_mode(0o700))?;
        fs::File::open(BASE)?.sync_all()?;
        Ok(Self {
            id: id.into(),
            identity: Identity::new(&path.symlink_metadata()?),
        })
    }
    fn verify(&self, uid: u32) -> Result<()> {
        ensure!(token(&self.id));
        let m = self.path().symlink_metadata()?;
        ensure!(
            m.is_dir()
                && m.mode() & 0o7777 == 0o700
                && m.uid() == uid
                && m.gid() == uid
                && self.identity == Identity::new(&m),
            "changed working directory"
        );
        Ok(())
    }
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct Mounts {
    pub uid: u32,
    named: BTreeMap<String, Volume>,
    readonly: std::collections::BTreeSet<String>,
    existing: std::collections::BTreeSet<String>,
    output: Option<[u64; 2]>,
    tmpfs: bool,
    input: Option<Input>,
    work: Option<Work>,
    secret: Option<Secret>,
}
impl Mounts {
    pub fn standalone(entries: Vec<(api::jobs::Mount, Volume)>) -> Result<Self> {
        let mut named = BTreeMap::new();
        let mut readonly = std::collections::BTreeSet::new();
        for (m, v) in entries {
            ensure!(v.name == m.name);
            if m.readonly {
                readonly.insert(m.target.clone());
            }
            ensure!(named.insert(m.target, v).is_none());
        }
        let plan = Self {
            uid: volume::OWNER,
            named,
            readonly,
            existing: Default::default(),
            output: None,
            tmpfs: false,
            input: None,
            work: None,
            secret: None,
        };
        plan.verify_sources()?;
        Ok(plan)
    }
    pub fn is_standalone(&self) -> bool {
        hub::policy().is_some_and(|p| {
            p.job_resources()
                && !p.allow_compose_mounts
                && self.uid == volume::OWNER
                && (1..=2).contains(&self.named.len())
                && self
                    .named
                    .iter()
                    .all(|(t, v)| p.job_target(&v.name) == Some(t.as_str()))
                && self.readonly.iter().all(|t| self.named.contains_key(t))
                && self.existing.is_empty()
                && self.output.is_none()
                && !self.tmpfs
                && self.input.is_none()
                && self.work.is_none()
                && self.secret.is_none()
        })
    }
    pub fn new(
        e: &Engine,
        project: &str,
        job: &api::ComposeJob,
        id: &str,
        input: Option<&Input>,
        secret: Option<Secret>,
    ) -> Result<Self> {
        let mut named = BTreeMap::new();
        let mut existing = std::collections::BTreeSet::new();
        let output = job.output.then(|| output_identity(job.uid)).transpose()?;
        let image = store::location(&hub::by_source(&job.image).context("missing image")?.key)?
            .join("rootfs");
        for (target, name) in &job.mounts {
            let source = image.join(&target[1..]);
            let seed = if source.try_exists()? {
                ensure!(source.symlink_metadata()?.is_dir());
                existing.insert(target.to_owned());
                (!job.nocopy.contains(target)).then_some(source.as_path())
            } else {
                None
            };
            let v = volume::provision(e, project, &job.name, name, target, job.uid, seed)?;
            named.insert(target.clone(), v);
        }
        let work = job
            .writable
            .then(|| Work::allocate(id, job.uid))
            .transpose()?;
        Ok(Self {
            uid: job.uid,
            secret,
            named,
            existing,
            readonly: job.readonly.clone(),
            tmpfs: job.tmpfs,
            output,
            input: if job.bind {
                Some(input.context("input unavailable")?.clone())
            } else {
                None
            },
            work,
        })
    }
    pub fn secret_version(&self) -> Option<&str> {
        self.secret.as_ref().map(|s| s.version.as_str())
    }
    pub fn compatible(&self, s: Option<&Secret>) -> bool {
        self.secret.as_ref() == s
    }
    pub fn next(&self, id: &str, replace: bool) -> Result<Self> {
        let mut plan = self.clone();
        if replace && self.writable() {
            plan.work = Some(Work::allocate(id, self.uid)?);
        }
        Ok(plan)
    }
    pub fn references(&self, v: &Volume) -> bool {
        self.named
            .values()
            .any(|x| x.id == v.id || x.name == v.name)
    }
    pub fn view(&self) -> Value {
        let named: Vec<_> = self
            .named
            .iter()
            .map(|(t, v)| json!({"name":v.name,"id":v.id,"target":t}))
            .collect();
        json!({"uid":self.uid,"volumes":named,"read_only":self.readonly,"output":self.output.is_some(),"tmpfs":self.tmpfs,"layer":self.work.as_ref().map(|w|&w.id),"input_read_only":self.input.is_some(),"work":self.work.as_ref().map(|w|&w.id)})
    }
    pub fn inventory(&self) -> Vec<api::inventory::Mount> {
        self.named
            .iter()
            .map(|(target, v)| api::inventory::Mount {
                name: v.name.clone(),
                target: target.clone(),
                writable: !self.readonly.contains(target),
            })
            .collect()
    }
    pub fn writable(&self) -> bool {
        self.work.is_some()
    }
    pub fn targets(&self) -> Vec<String> {
        self.named
            .keys()
            .filter(|t| !self.existing.contains(*t))
            .map(|s| s[1..].to_string())
            .chain(self.output.map(|_| "export".into()))
            .chain(self.tmpfs.then(|| "scratch".into()))
            .chain(self.work.as_ref().map(|_| "state".into()))
            .chain(self.input.as_ref().map(|_| "input".into()))
            .chain(self.secret.as_ref().map(|_| "run/secrets".into()))
            .chain(self.work.as_ref().map(|_| "work".into()))
            .collect()
    }
    pub fn verify_sources(&self) -> Result<()> {
        ensure!(
            (self.is_standalone() || hub::policy().is_some_and(|p| p.allow_compose_mounts))
                && (1..=65532).contains(&self.uid)
        );
        for (target, v) in &self.named {
            ensure!(api::volume_target(target) && v.uid == self.uid);
            v.verify()?;
        }
        if let Some(expected) = self.output {
            ensure!(output_identity(self.uid)? == expected, "output changed");
        }
        if let Some(input) = &self.input {
            ensure!(input == &Input::pin()?, "bind source replaced");
        }
        if let Some(s) = &self.secret {
            ensure!(
                s == &Secret::pin(&s.name, &s.version, self.uid)?,
                "credential source changed"
            );
        }
        if let Some(work) = &self.work {
            work.verify(self.uid)?;
        }
        Ok(())
    }
    pub fn verify(&self, root: &Path, create: bool) -> Result<()> {
        self.verify_sources()?;
        if self.secret.is_some() {
            ensure!(root.join("run").symlink_metadata()?.is_dir());
        }
        self.check_private(root, create)?;
        for target in &self.existing {
            ensure!(root.join(&target[1..]).symlink_metadata()?.is_dir());
        }
        for target in self.targets() {
            if target == "state" {
                continue;
            }
            let path = root.join(target);
            if create {
                fs::create_dir(&path)?;
                fs::set_permissions(&path, fs::Permissions::from_mode(0o555))?;
            }
            let m = path.symlink_metadata()?;
            ensure!(
                m.is_dir()
                    && m.uid() == 0
                    && m.gid() == 0
                    && m.mode() & 0o7777 == 0o555
                    && fs::read_dir(path)?.next().is_none()
            );
        }
        Ok(())
    }
    pub fn configure(&self, spec: &mut Value) {
        spec["process"]["user"] = json!({"uid":self.uid,"gid":self.uid});
        spec["root"]["readonly"] = json!(!self.writable());
        if !self.is_standalone() {
            spec["linux"]["seccomp"]["syscalls"][0]["names"]
                .as_array_mut()
                .unwrap()
                .extend(["lstat", "pwritev", "pwritev2"].map(|s| json!(s)));
        }
        let mut mount = |target: &str, path: PathBuf, access: &str| {
            spec["mounts"].as_array_mut().unwrap().push(json!({"destination":target,"source":path,"type":"bind","options":["bind","nodev","noexec","nosuid",access]}));
        };
        for (target, v) in &self.named {
            mount(
                target,
                v.path(),
                if self.readonly.contains(target) {
                    "ro"
                } else {
                    "rw"
                },
            )
        }
        if let Some(s) = &self.secret {
            mount("/run/secrets", s.source(), "ro");
        }
        if self.output.is_some() {
            mount("/export", layer::output(), "rw");
        }
        if self.input.is_some() {
            mount("/input", INPUT.into(), "ro")
        }
        if let Some(w) = &self.work {
            mount("/work", w.path(), "rw")
        }
        if self.tmpfs {
            let uid = self.uid;
            spec["mounts"].as_array_mut().unwrap().push(json!({"type":"tmpfs","destination":"/scratch","source":"tmpfs","options":["noexec","nosuid","nodev","size=1m","mode=700",format!("uid={uid}"),format!("gid={uid}")]}));
        }
    }
    // Only after every attempt is collected. No named volume or input
    // path participates in generation garbage collection.
    pub fn retire(&self) -> Result<()> {
        self.retire_layer()?;
        if let Some(w) = &self.work {
            if w.path()
                .symlink_metadata()
                .is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound)
            {
                return Ok(());
            }
            w.verify(self.uid)?;
            fs::remove_dir_all(w.path())?;
            fs::File::open(BASE)?.sync_all()?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn plan_uses_only_identity_paths_and_distinct_access_modes() {
        let identity = Identity {
            device: 1,
            inode: 2,
        };
        let mut mounts = Mounts {
            uid: 70,
            secret: None,
            named: BTreeMap::new(),
            existing: Default::default(),
            readonly: Default::default(),
            tmpfs: false,
            output: None,
            input: Some(Input {
                dir: identity.clone(),
                file: identity.clone(),
                hash: "a".repeat(64),
                name: "test.sql".into(),
            }),
            work: Some(Work {
                id: "c".repeat(32),
                identity,
            }),
        };
        for (t, c) in [("/data", 'a'), ("/reports", 'b')] {
            let v = Volume {
                name: "label".into(),
                id: c.to_string().repeat(32),
                device: 1,
                inode: 3,
                uid: 70,
            };
            mounts.named.insert(t.into(), v);
        }
        let mut spec: Value = serde_json::from_str(TEMPLATE).unwrap();
        mounts.configure(&mut spec);
        let targets = mounts.targets();
        assert_eq!(targets, ["data", "reports", "state", "input", "work"]);
        let all = spec["mounts"].as_array().unwrap();
        let actual: Vec<_> = all.iter().filter(|m| m["type"] == "bind").collect();
        assert_eq!(actual.len(), 4);
        for m in actual {
            let access = if m["destination"] == "/input" {
                "ro"
            } else {
                "rw"
            };
            assert_eq!(
                m["options"],
                json!(["bind", "nodev", "noexec", "nosuid", access])
            );
            assert!(!m["source"].as_str().unwrap().contains("label"));
        }
    }
}
