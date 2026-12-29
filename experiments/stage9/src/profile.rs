//! Fixed fixtures for the historical trials and the first alpha.
use super::*;
use crate::engine::Intent;
use std::os::unix::fs::PermissionsExt;

// Only the manager's controller environment can enable the additional fixed
// stage 9 fault cases on a disposable guest. CLI arguments cannot opt in.
fn qualification() -> bool {
    cfg!(feature = "alpha")
        && env::var_os("SKIFFLET_QUALIFICATION").as_deref() == Some(std::ffi::OsStr::new("1"))
}

pub fn refusal(_: &str) -> Result<Option<Value>> {
    Ok(None)
}
// Historical profiles have no storage attachments.
pub type Attachment = ();
pub fn attachment(_: &crate::engine::Engine, _: &[&str]) -> Result<Option<Attachment>> {
    Ok(None)
}
impl Intent {
    pub fn discard_root(&self) -> Result<()> { Ok(()) }
    pub fn describe_main(&self, _: &mut Value) {}
    pub fn source(&self) -> PathBuf {
        Path::new(BIN).with_file_name(if self.profile == "term" {
            "counter"
        } else if matches!(
            self.profile.as_str(),
            "memory" | "deny" | "pids" | "cpu" | "missing" | "controller"
        ) {
            "limits"
        } else {
            "job"
        })
    }
    pub fn config(&self) -> String {
        let template = if self.profile == "pids" {
            TEMPLATE.replace(r#""pause","#, r#""fork", "pause","#)
        } else {
            TEMPLATE.into()
        };
        template.replace("@ID@", &self.id).replace(
            "@MODE@",
            if self.profile == "before" {
                "term"
            } else {
                &self.profile
            },
        )
    }

    pub fn verify_source(&self) -> Result<String> {
        Ok(digest(fs::read(self.source())?))
    }
    pub fn executable(&self) -> &'static str {
        "fixture"
    }
    pub fn prepare_root(&self, root: &Path) -> Result<()> {
        fs::create_dir_all(root)?;
        for name in ["proc", "dev", "tmp"] {
            let p = root.join(name);
            fs::create_dir(&p)?;
            fs::set_permissions(p, fs::Permissions::from_mode(0o555))?;
        }
        fs::hard_link(self.source(), root.join("fixture"))?;
        ensure!(digest(fs::read(root.join("fixture"))?) == self.fixture);

        Ok(())
    }
}
pub fn resolve(name: &str, command: &[&str]) -> Option<&'static str> {
    if !command.is_empty() {
        return None;
    }
    #[cfg(feature = "catalog")]
    if !qualification()
        && !matches!(
            name,
            "checkout-a" | "checkout-b" | "job-error" | "setup-failure"
        )
    {
        return None;
    }
    let mode = match name {
        "checkout-a" | "checkout-b" | "checkout-c" => "term",
        "job-zero" => "exit0",
        "job-error" => "exit42",
        "setup-failure" => "before",
        "limit-pids" => "pids",
        "limit-cpu" => "cpu",
        "limit-memory" => "memory",
        "denied" => "deny",
        "missing-leaf" => "missing",
        "missing-controller" => "controller",
        _ => return None,
    };
    Some(mode)
}
pub const TRIAL_FAULTS: bool = true;

pub fn capacity() -> usize {
    if cfg!(feature = "catalog") && !qualification() {
        2
    } else {
        8
    }
}
pub fn deployment() -> Result<String> {
    let profile = serde_json::to_string(
        &json!({"schema":1,"policy":digest(TEMPLATE),"lock":digest(include_str!("../Cargo.lock")),"binary":digest(fs::read("/proc/self/exe")?),"counter":digest(fs::read(Path::new(BIN).with_file_name("counter"))?),"limits":digest(fs::read(Path::new(BIN).with_file_name("limits"))?),"job":digest(fs::read(Path::new(BIN).with_file_name("job"))?)}),
    )?;
    Ok(profile)
}
pub fn revision(_: &str) -> Result<String> {
    Ok("v1".into())
}
pub fn log_line(s: &str) -> bool {
    s.starts_with("stage1 ") || s.starts_with("stage2 ") || s.starts_with("stage4 ")
}
