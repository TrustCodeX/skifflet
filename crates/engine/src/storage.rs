//! Controller-selected sources for fixed jobs and authorized OCI projects.
use super::*;
use engine::{Engine, Intent};
use serde::{Deserialize, Serialize};
use std::os::unix::fs::{chown, PermissionsExt};
use volume::{Volume, OWNER};

const INPUT: &str = "/srv/skifflet-v0160/input";
const MARKER: &[u8] = b"skifflet-bind-v1\n";

#[derive(Serialize, Deserialize, Debug, PartialEq, Clone)]
struct Input {
    device: u64,
    directory: u64,
    file: u64,
}
impl Input {
    fn probe() -> Result<Self> {
        let dir = Path::new(INPUT);
        for p in dir.ancestors() {
            let m = p.symlink_metadata()?;
            ensure!(m.is_dir() && m.uid() == 0 && m.gid() == 0 && m.mode() & 0o7022 == 0);
        }
        let m = dir.symlink_metadata()?;
        let file = dir.join("marker");
        let f = file.symlink_metadata()?;
        ensure!(
            m.mode() & 0o777 == 0o555
                && fs::read_dir(dir)?.count() == 1
                && f.is_file()
                && f.uid() == 0
                && f.gid() == 0
                && f.mode() & 0o7777 == 0o444
                && f.nlink() == 1
                && f.dev() == m.dev()
                && f.len() == MARKER.len() as u64
                && fs::read(file)? == MARKER,
            "invalid operator input"
        );
        Ok(Self {
            device: m.dev(),
            directory: m.ino(),
            file: f.ino(),
        })
    }
    fn pinned(engine: &Engine) -> Result<Self> {
        let input = Self::probe()?;
        engine.db.execute_batch("CREATE TABLE IF NOT EXISTS bind_identity (slot INTEGER PRIMARY KEY CHECK(slot=1), identity TEXT NOT NULL)")?;
        let encoded = serde_json::to_string(&input)?;
        engine.db.execute(
            "INSERT OR IGNORE INTO bind_identity VALUES(1,?)",
            [&encoded],
        )?;
        let stored: String =
            engine
                .db
                .query_row("SELECT identity FROM bind_identity WHERE slot=1", [], |r| {
                    r.get(0)
                })?;
        ensure!(stored == encoded, "operator input changed");
        Ok(input)
    }
}

#[derive(Serialize, Deserialize, Debug, PartialEq, Clone)]
enum Source {
    Local { volume: Volume, readonly: bool },
    Input(Input),
    Scratch,
}
#[derive(Serialize, Deserialize, Debug, PartialEq, Clone, Copy)]
enum Job {
    Standalone,
    Application,
    Counter,
    Copy,
    Read,
    Sleep,
}
#[derive(Serialize, Deserialize, Debug, PartialEq, Clone)]
pub struct Attachment {
    source: Source,
    job: Job,
}

enum Selection<'a> {
    Local(&'a str, bool),
    Input,
    Scratch,
}

fn parse<'a>(cmd: &[&'a str]) -> Option<(Selection<'a>, Job)> {
    let (source, rest, file) = match cmd {
        ["--volume", spec, "--", rest @ ..] => {
            let (name, target) = spec.split_once(':')?;
            if !volume::valid(name) || !matches!(target, "/data" | "/data:ro") {
                return None;
            }
            (
                Selection::Local(name, target.ends_with(":ro")),
                rest,
                "/data/release",
            )
        }
        ["--bind", "input:/input:ro", "--", rest @ ..] => (Selection::Input, rest, "/input/marker"),
        ["--writable-root", "--", rest @ ..] => (Selection::Scratch, rest, "/work/release"),
        _ => return None,
    };
    let destination = match source {
        Selection::Input => "/input/probe",
        Selection::Local(_, true) => "/data/probe",
        _ => file,
    };
    let job = match rest {
        ["cat", path] if *path == file => Job::Read,
        ["cp", "/etc/alpine-release", path] if *path == destination => Job::Copy,
        ["sleep", "8"] => Job::Sleep,
        _ => return None,
    };
    Some((source, job))
}
pub fn mode(cmd: &[&str]) -> Option<&'static str> {
    parse(cmd).map(|(_, job)| {
        if job == Job::Sleep {
            "alpine-sleep"
        } else {
            "alpine-storage"
        }
    })
}

// Check the name only when admitting a new request. A historical receipt
// remains valid even after the volume has been removed.
pub fn available(engine: &Engine, cmd: &[&str]) -> Result<bool> {
    if let Some((Selection::Local(name, _), _)) = parse(cmd) {
        let Some(v) = volume::lookup(engine, name)? else {
            return Ok(false);
        };
        return Ok(!engine.owns_volume(&v.id)?);
    }
    Ok(true)
}

pub fn attachment(engine: &Engine, cmd: &[&str]) -> Result<Option<Attachment>> {
    let Some((selection, job)) = parse(cmd) else {
        return Ok(None);
    };
    let source = match selection {
        Selection::Local(name, readonly) => {
            let volume = volume::lookup(engine, name)?.context("volume missing")?;
            volume.has_release()?;
            Source::Local { volume, readonly }
        }
        Selection::Input => Source::Input(Input::pinned(engine)?),
        Selection::Scratch => Source::Scratch,
    };
    Ok(Some(Attachment { source, job }))
}
impl Attachment {
    pub fn standalone(volume: Volume, readonly: bool) -> Self {
        Self {
            job: Job::Standalone,
            source: Source::Local { volume, readonly },
        }
    }
    pub fn approved_job(&self) -> bool {
        self.job == Job::Standalone
            && matches!(&self.source, Source::Local{volume,..} if volume.uid == OWNER && hub::policy().and_then(|p|p.job_volume.as_ref()) == Some(&volume.name))
    }
    pub fn application(volume: Option<Volume>) -> Self {
        Self {
            job: Job::Application,
            source: volume.map_or(Source::Scratch, |volume| Source::Local {
                volume,
                readonly: false,
            }),
        }
    }
    pub fn is_application(&self) -> bool {
        self.job == Job::Application
            && matches!(
                self.source,
                Source::Local {
                    readonly: false,
                    ..
                } | Source::Scratch
            )
    }

    pub fn counter(volume: Volume) -> Result<Self> {
        volume.has_count()?;
        Ok(Self {
            source: Source::Local {
                volume,
                readonly: false,
            },
            job: Job::Counter,
        })
    }
    pub fn counter_id(&self) -> Option<&str> {
        match &self.source {
            Source::Local {
                volume,
                readonly: false,
            } if self.job == Job::Counter => Some(&volume.id),
            _ => None,
        }
    }
    pub fn references(&self, v: &Volume) -> bool {
        matches!(&self.source,Source::Local{volume,..} if volume.id==v.id || volume.name==v.name)
    }
    pub fn scratch(&self) -> bool {
        matches!(self.source, Source::Scratch)
    }
    pub fn target(&self) -> &'static str {
        match self.source {
            Source::Local { .. } => "data",
            Source::Input(_) => "input",
            Source::Scratch => "work",
        }
    }
    pub fn view(&self) -> Value {
        match &self.source {
            Source::Local { volume, readonly } => {
                json!({"type":"volume","id":volume.id,"name":volume.name,"readonly":readonly,"target":"/data"})
            }
            Source::Input(_) => json!({"type":"bind","readonly":true,"target":"/input"}),
            Source::Scratch => json!({"type":"writable-root","target":"/work"}),
        }
    }
    pub fn configure(&self, spec: &mut Value) {
        let file = match &self.source {
            Source::Local { readonly: true, .. } if self.job == Job::Copy => "/data/probe",
            Source::Input(_) if self.job == Job::Copy => "/input/probe",
            Source::Local { .. } => "/data/release",
            Source::Input(_) => "/input/marker",
            Source::Scratch => "/work/release",
        };
        match self.job {
            Job::Read => spec["process"]["args"] = json!(["/bin/busybox", "cat", file]),
            Job::Copy => {
                spec["process"]["args"] =
                    json!(["/bin/busybox", "cp", "/etc/alpine-release", file]);
                spec["linux"]["seccomp"]["syscalls"][0]["names"]
                    .as_array_mut()
                    .unwrap()
                    .extend(["lstat", "umask", "sendfile", "copy_file_range"].map(|s| json!(s)));
            }
            // musl checks path components and can use vectored positional writes.
            Job::Application => spec["linux"]["seccomp"]["syscalls"][0]["names"]
                .as_array_mut()
                .unwrap()
                .extend(["lstat", "pwritev", "pwritev2"].map(|s| json!(s))),
            Job::Standalone | Job::Sleep | Job::Counter => {}
        }
        let (source, access) = match &self.source {
            Source::Local { volume, readonly } => {
                (volume.path(), if *readonly { "ro" } else { "rw" })
            }
            Source::Input(_) => (PathBuf::from(INPUT), "ro"),
            Source::Scratch => {
                spec["root"]["readonly"] = json!(false);
                return;
            }
        };
        spec["mounts"].as_array_mut().unwrap().push(json!({
            "destination":format!("/{}",self.target()),"type":"bind","source":source,
            "options":["bind","nodev","nosuid","noexec",access]
        }));
    }
    pub fn prepare(&self, root: &Path) -> Result<()> {
        let dir = root.join(self.target());
        fs::create_dir(&dir)?;
        if self.scratch() {
            chown(&dir, Some(OWNER), Some(OWNER))?;
        }
        fs::set_permissions(
            &dir,
            fs::Permissions::from_mode(if self.scratch() { 0o700 } else { 0o555 }),
        )?;
        fs::File::open(dir)?.sync_all()?;
        self.verify(root)
    }
    pub fn verify(&self, root: &Path) -> Result<()> {
        let dir = root.join(self.target());
        let m = dir.symlink_metadata()?;
        let (uid, mode) = if self.scratch() {
            (OWNER, 0o700)
        } else {
            (0, 0o555)
        };
        ensure!(
            m.is_dir()
                && m.uid() == uid
                && m.gid() == uid
                && m.mode() & 0o7777 == mode
                && fs::read_dir(dir)?.next().is_none()
        );
        match &self.source {
            Source::Local { volume, .. } => {
                volume.verify()?;
                if self.job == Job::Standalone {
                    ensure!(self.approved_job());
                } else if self.job == Job::Application {
                    volume.database()?;
                } else if self.job == Job::Counter {
                    volume.has_count()?;
                } else {
                    volume.has_release()?;
                }
            }
            Source::Input(input) => ensure!(Input::probe()? == *input),
            Source::Scratch => {}
        }
        Ok(())
    }
}

impl Intent {
    pub fn discard_root(&self) -> Result<()> {
        if self.storage.as_ref().is_some_and(Attachment::scratch) || self.mounts.is_some() {
            private(&self.dir())?;
            let bundle = self.dir().join("bundle");
            let m = bundle.symlink_metadata()?;
            ensure!(m.is_dir() && m.uid() == 0 && m.mode() & 0o7777 == 0o555);
            let root = bundle.join("rootfs");
            match root.symlink_metadata() {
                Ok(m) => {
                    ensure!(m.is_dir() && m.uid() == 0 && m.mode() & 0o7777 == 0o555);
                    if let Some(mounts) = self.mounts.as_ref().filter(|m| m.writable()) {
                        mounts.retain(&root)?;
                    } else {
                        fs::remove_dir_all(root)?;
                    }
                }
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
                Err(e) => return Err(e.into()),
            }
            fs::File::open(bundle)?.sync_all()?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn application_storage_preserves_the_image_command() {
        let mut spec: Value = serde_json::from_str(TEMPLATE).unwrap();
        let args = spec["process"]["args"].clone();
        Attachment::application(None).configure(&mut spec);
        assert_eq!(spec["process"]["args"], args);
        assert_eq!(spec["root"]["readonly"], false);
        assert!(spec["linux"]["seccomp"]["syscalls"][0]["names"]
            .as_array()
            .unwrap()
            .contains(&json!("lstat")));
    }
    #[test]
    fn copy_syscalls_are_scoped_to_the_reviewed_copy_job() {
        for job in [Job::Read, Job::Copy] {
            let a = Attachment {
                source: Source::Scratch,
                job,
            };
            let mut spec: Value = serde_json::from_str(TEMPLATE).unwrap();
            a.configure(&mut spec);
            assert_eq!(spec["root"]["readonly"], false);
            let calls = spec["linux"]["seccomp"]["syscalls"][0]["names"]
                .as_array()
                .unwrap();
            assert_eq!(calls.contains(&json!("lstat")), job == Job::Copy);
            for name in ["mount", "unlink", "socket", "chmod", "chown"] {
                assert!(!calls.contains(&json!(name)));
            }
        }
    }
    #[test]
    fn reject_unreviewed_selectors_and_commands() {
        for cmd in [
            &["--bind", "input:/input:rw", "--", "cat", "/input/marker"][..],
            &["--bind", "/tmp:/input:ro", "--", "cat", "/input/marker"],
            &["--volume", "a:/other", "--", "sleep", "8"],
            &["--volume", "../a:/data", "--", "sleep", "8"],
            &["--volume", "a:/data", "--", "cat", "/etc/passwd"],
            &["--writable-root", "--", "sh"],
        ] {
            assert!(mode(cmd).is_none())
        }
        assert_eq!(
            mode(&["--bind", "input:/input:ro", "--", "sleep", "8"]),
            Some("alpine-sleep")
        );
        assert_eq!(
            mode(&["--volume", "a:/data:ro", "--", "cat", "/data/release"]),
            Some("alpine-storage")
        );
    }
}
