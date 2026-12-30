//! A retained root is a full private copy. Move it only after collection.
//! The root and the identity receipt stay in root-owned directories.
use super::*;
use std::os::unix::fs::MetadataExt;
const OUTPUT: &str = "/srv/skifflet-v0160/output";

pub(super) fn output() -> PathBuf {
    OUTPUT.into()
}

pub fn supported(path: &Path) -> Result<()> {
    use std::os::unix::ffi::OsStrExt;
    let path = std::ffi::CString::new(path.as_os_str().as_bytes())?;
    let mut info = std::mem::MaybeUninit::<libc::statfs>::uninit();
    // SAFETY: statfs fills the output on success and the path is NUL terminated.
    ensure!(unsafe { libc::statfs(path.as_ptr(), info.as_mut_ptr()) } == 0);
    // SAFETY: statfs succeeded above.
    ensure!(
        unsafe { info.assume_init() }.f_type == libc::EXT4_SUPER_MAGIC,
        "unsupported local filesystem"
    );
    Ok(())
}
fn ordinary_files(path: &Path, uid: u32) -> Result<()> {
    let mut bytes = 0;
    for (index, entry) in fs::read_dir(path)?.enumerate() {
        ensure!(index < 256, "too many private files");
        let m = entry?.path().symlink_metadata()?;
        ensure!(
            m.is_file()
                && m.nlink() == 1
                && m.uid() == uid
                && m.gid() == uid
                && m.mode() & 0o7000 == 0,
            "unsupported mutable entry"
        );
        bytes += m.len();
        ensure!(bytes <= 16 << 20, "private write budget");
    }
    Ok(())
}

pub fn output_identity(uid: u32) -> Result<[u64; 2]> {
    let path = output();
    supported(&path)?;
    let m = path.symlink_metadata()?;
    for parent in path.ancestors().skip(1) {
        let a = parent.symlink_metadata()?;
        ensure!(
            a.is_dir()
                && a.uid() == 0
                && a.gid() == 0
                && a.mode() & 0o7022 == 0
                && a.dev() == m.dev(),
            "untrusted output ancestor"
        );
    }
    ensure!(
        m.is_dir() && m.uid() == uid && m.gid() == uid && m.mode() & 0o7777 == 0o700,
        "unsafe output directory"
    );
    ordinary_files(&path, uid)?;
    Ok([m.dev(), m.ino()])
}

impl Work {
    fn layer(&self) -> Result<PathBuf> {
        ensure!(token(&self.id));
        Ok(Path::new(BASE).join(format!("layer-{}", self.id)))
    }
    fn pin(&self, path: &Path, create: bool) -> Result<()> {
        let m = path.symlink_metadata()?;
        ensure!(m.is_dir() && m.uid() == 0 && m.gid() == 0 && m.mode() & 0o7777 == 0o555);
        let dir = self.layer()?;
        if create {
            fs::create_dir(&dir)?;
        }
        let parent = dir.symlink_metadata()?;
        ensure!(
            parent.is_dir()
                && parent.uid() == 0
                && parent.mode() & 0o077 == 0
                && parent.dev() == m.dev()
        );
        let expected = format!("{}:{}", m.dev(), m.ino());
        let identity = dir.join("identity");
        if create {
            use std::io::Write;
            let mut f = fs::File::create_new(&identity)?;
            f.write_all(expected.as_bytes())?;
            f.sync_all()?;
            fs::File::open(&dir)?.sync_all()?;
            fs::File::open(BASE)?.sync_all()?;
        }
        ensure!(
            fs::read_to_string(identity)? == expected,
            "root identity changed"
        );
        Ok(())
    }
}

impl Mounts {
    pub(super) fn check_private(&self, root: &Path, create: bool) -> Result<()> {
        if let Some(w) = &self.work {
            let state = root.join("state");
            if create {
                fs::create_dir(&state)?;
                chown(&state, Some(self.uid), Some(self.uid))?;
                fs::set_permissions(&state, fs::Permissions::from_mode(0o700))?;
                fs::set_permissions(root, fs::Permissions::from_mode(0o555))?;
            }
            w.pin(root, create)?;
            let m = state.symlink_metadata()?;
            ensure!(
                m.is_dir()
                    && m.mode() & 0o7777 == 0o700
                    && m.uid() == self.uid
                    && m.gid() == self.uid
            );
            ordinary_files(&state, self.uid)?;
        }
        Ok(())
    }
    pub fn resume(&self, id: &str, root: &Path) -> Result<bool> {
        let Some(w) = &self.work else {
            return Ok(false);
        };
        if id == w.id {
            return Ok(false);
        }
        let saved = w.layer()?.join("rootfs");
        self.verify(&saved, false)?;
        ensure!(!root.try_exists()?);
        fs::rename(saved, root)?;
        fs::File::open(w.layer()?)?.sync_all()?;
        Ok(true)
    }
    pub fn retain(&self, root: &Path) -> Result<()> {
        let w = self.work.as_ref().context("missing snapshot")?;
        w.pin(root, false)?;
        let dir = w.layer()?;
        let saved = dir.join("rootfs");
        ensure!(!saved.try_exists()?);
        fs::rename(root, saved)?;
        fs::File::open(dir)?.sync_all()?;
        Ok(())
    }
    pub(super) fn retire_layer(&self) -> Result<()> {
        let Some(w) = &self.work else { return Ok(()) };
        let dir = w.layer()?;
        if !dir.try_exists()? {
            return Ok(());
        }
        let saved = dir.join("rootfs");
        w.pin(&saved, false)?;
        self.check_private(&saved, false)?;
        fs::remove_dir_all(&saved)?;
        fs::remove_file(dir.join("identity"))?;
        fs::remove_dir(dir)?;
        Ok(())
    }
}
