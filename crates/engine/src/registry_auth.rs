//! ADR 0095. The root controller selects one read-only descriptor. Only
//! the isolated worker reads its contents. No token in controller messages.
use super::*;
use std::os::unix::fs::OpenOptionsExt;

const DIRECTORY: &str = "/run/skifflet-registry";
const MODE: &str = "SKIFFLET_REGISTRY_AUTH";

pub fn enabled() -> Result<bool> {
    match env::var_os(MODE) {
        None => Ok(false),
        Some(mode) => {
            ensure!(
                mode == "bearer" && delegation::policy().is_some(),
                "invalid registry mode"
            );
            Ok(true)
        }
    }
}

pub fn credential(image: &str) -> Result<Option<fs::File>> {
    if !enabled()? {
        return Ok(None);
    }
    ensure!(delegation::policy().context("delegation")?.image(image) && hub::current());
    let (repository, _) = image.split_once('@').context("missing digest")?;
    let dir = Path::new(DIRECTORY);
    let m = dir.symlink_metadata()?;
    ensure!(m.is_dir() && m.uid() == 0 && m.gid() == 0 && m.mode() & 0o7777 == 0o700);

    let ca = fs::symlink_metadata("/opt/skifflet-v0380/registry.pem")?;
    ensure!(ca.is_file() && ca.uid() == 0 && ca.nlink() == 1 && ca.mode() & 0o022 == 0);
    let file = fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(dir.join(digest(repository)))?;
    let m = file.metadata()?;
    ensure!(
        m.is_file()
            && m.uid() == 0
            && m.gid() == 0
            && m.nlink() == 1
            && m.mode() & 0o7777 == 0o400
            && (1..=4097).contains(&m.len()),
        "untrusted registry credential"
    );
    Ok(Some(file))
}
