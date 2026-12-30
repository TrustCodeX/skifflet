//! Pin metadata only. The engine never reads credential bytes.
use super::*;
const BASE_DIR: &str = "/run/skifflet-v0210-credentials";

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct Secret {
    pub(super) name: String,
    pub(super) version: String,
    dir: Identity,
    file: Identity,
    changed: (i64, i64),
}
impl Secret {
    pub(super) fn pin(name: &str, version: &str, uid: u32) -> Result<Self> {
        ensure!(
            hub::current()
                && !version.is_empty()
                && version.bytes().all(|b| b.is_ascii_alphanumeric())
                && !name.is_empty()
                && name
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b))
        );
        let base = Path::new(BASE_DIR);
        let locked = base.symlink_metadata()?;
        ensure!(
            locked.is_dir()
                && locked.uid() == 0
                && locked.gid() == 0
                && locked.mode() & 0o7777 == 0o700
        );
        let path = base.join(format!("{name}-{version}"));
        let d = path.symlink_metadata()?;
        ensure!(
            d.is_dir()
                && d.uid() == 0
                && d.gid() == 0
                && d.mode() & 0o7777 == 0o555
                && d.dev() == locked.dev()
        );
        let m = path.join(name).symlink_metadata()?;
        ensure!(
            m.is_file()
                && m.uid() == uid
                && m.gid() == uid
                && m.mode() & 0o7777 == 0o400
                && m.nlink() == 1
                && m.dev() == d.dev()
                && (1..=256).contains(&m.len())
                && fs::read_dir(path)?.count() == 1,
            "unsafe credential source"
        );
        Ok(Self {
            name: name.into(),
            version: version.into(),
            dir: Identity::new(&d),
            file: Identity::new(&m),
            changed: (m.ctime(), m.ctime_nsec()),
        })
    }
    pub(super) fn source(&self) -> PathBuf {
        Path::new(BASE_DIR).join(format!("{}-{}", self.name, self.version))
    }
    pub fn preflight(root: &Path, name: &str, version: &str, uid: u32) -> Result<Self> {
        ensure!(root.join("run").symlink_metadata()?.is_dir());
        ensure!(root
            .join("run/secrets")
            .symlink_metadata()
            .is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound));
        Self::pin(name, version, uid)
    }
}
