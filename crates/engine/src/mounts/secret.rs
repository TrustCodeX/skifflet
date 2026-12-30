//! Pin metadata only. The engine never reads credential bytes.
use super::*;
const BASE_DIR: &str = "/run/skifflet-v0160-credentials";
const APP: &str = "/opt/skifflet-v0160/skifflet-app";

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct Secret {
    pub(super) name: String,
    dir: Identity,
    file: Identity,
    changed: (i64, i64),
}
impl Secret {
    pub(super) fn pin(name: &str, uid: u32) -> Result<Self> {
        ensure!(hub::policy().is_some_and(|p| p.secret_application_digest.is_some()));
        ensure!(matches!((name, uid), ("password", 70) | ("pgpass", 65532)));
        let base = Path::new(BASE_DIR);
        let locked = base.symlink_metadata()?;
        ensure!(
            locked.is_dir()
                && locked.uid() == 0
                && locked.gid() == 0
                && locked.mode() & 0o7777 == 0o700
        );
        let path = base.join(name);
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
            dir: Identity::new(&d),
            file: Identity::new(&m),
            changed: (m.ctime(), m.ctime_nsec()),
        })
    }
    pub(super) fn source(&self) -> PathBuf {
        Path::new(BASE_DIR).join(&self.name)
    }
    pub(super) fn client(&self) -> bool {
        self.name == "pgpass"
    }
    fn check_app(path: &Path) -> Result<()> {
        let hash = profile::init_digest(path)?;
        ensure!(
            hub::policy().and_then(|p| p.secret_application_digest.as_ref()) == Some(&hash),
            "unapproved application"
        );
        Ok(())
    }
    pub fn preflight(root: &Path, name: &str, uid: u32) -> Result<Self> {
        ensure!(root.join("run").symlink_metadata()?.is_dir());
        for target in ["run/secrets", "skifflet-app"] {
            ensure!(root
                .join(target)
                .symlink_metadata()
                .is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound));
        }
        Self::check_app(Path::new(APP))?;
        Self::pin(name, uid)
    }
    pub(super) fn verify_app(&self, root: &Path, create: bool) -> Result<()> {
        if self.client() {
            let dest = root.join("skifflet-app");
            if create {
                let mut f = fs::File::create_new(&dest)?;
                std::io::copy(&mut fs::File::open(APP)?, &mut f)?;
                f.set_permissions(fs::Permissions::from_mode(0o555))?;
                f.sync_all()?;
            }
            Self::check_app(&dest)?;
        }
        Ok(())
    }
}
