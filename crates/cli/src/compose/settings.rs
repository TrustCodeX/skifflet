//! Explicit public settings only. Resolve after parsing YAML.
use super::*;

pub(super) fn public(name: &str, value: &str) -> bool {
    skifflet_client::valid_name(name)
        && name.bytes().all(|b| !b.is_ascii_lowercase())
        && !["PASSWORD", "SECRET", "TOKEN", "KEY", "PASSWD"]
            .iter()
            .any(|s| name.contains(s))
        && value.len() <= 128
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-:/".contains(&b))
}

fn assignments(text: &str) -> Result<BTreeMap<&str, &str>> {
    ensure!(text.len() <= 4096, "settings exceed 4 KiB");
    let mut vars = BTreeMap::new();
    for line in text
        .lines()
        .filter(|l| !l.is_empty() && !l.starts_with('#'))
    {
        let (name, value) = line.split_once('=').context("expected NAME=value")?;
        ensure!(
            public(name, value) && vars.insert(name, value).is_none(),
            "invalid or repeated public setting"
        );
    }
    Ok(vars)
}

// Only sibling files. Pin the project directory and open a single component.
fn read_public(root: &std::path::Path, name: &str) -> Result<String> {
    use std::os::fd::{AsRawFd, FromRawFd};
    ensure!(
        !name.is_empty()
            && name.len() <= 128
            && name.ends_with(".env")
            && name
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b)),
        "expected a sibling .env file"
    );
    let parent = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_DIRECTORY | libc::O_NOFOLLOW)
        .open(root)?;
    let path = std::ffi::CString::new(name)?;
    // SAFETY: the parent descriptor and CString remain valid. Transfer ownership once.
    let fd = unsafe {
        libc::openat(
            parent.as_raw_fd(),
            path.as_ptr(),
            libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_NONBLOCK | libc::O_CLOEXEC,
        )
    };
    ensure!(fd >= 0, "unable to open public environment file");
    let file = unsafe { std::fs::File::from_raw_fd(fd) };
    use std::os::unix::fs::MetadataExt;
    let m = file.metadata()?;
    ensure!(
        m.is_file() && m.nlink() == 1,
        "expected a regular file with a single link"
    );
    let mut value = String::new();
    file.take(4097).read_to_string(&mut value)?;
    Ok(value)
}
pub(super) fn resolve(doc: &mut Value, text: &str, root: Option<&std::path::Path>) -> Result<()> {
    let vars = assignments(text)?;
    if let Some(services) = doc.get_mut("services").and_then(Value::as_object_mut) {
        ensure!(services.len() <= 32, "too many services");
        for (key, service) in services {
            ensure!(name_ok(key), "invalid service name");
            let svc = service
                .as_object_mut()
                .context("service must be a mapping")?;
            let mut merged = Map::new();
            if let Some(files) = svc.remove("env_file") {
                let files = match files {
                    Value::Array(v) => v,
                    other => vec![other],
                };
                ensure!(
                    (1..=4).contains(&files.len()),
                    "services.{key}.env_file needs 1 to 4 files"
                );
                for (i, file) in files.iter().enumerate() {
                    let values = read_public(
                        root.context("project root required")?,
                        file.as_str().context("expected file name")?,
                    )
                    .with_context(|| format!("services.{key}.env_file[{i}]"))?;
                    for (k, v) in assignments(&values)
                        .with_context(|| format!("services.{key}.env_file[{i}]"))?
                    {
                        merged.insert(k.into(), v.into());
                    }
                }
            }
            if let Some(explicit) = svc.get("environment") {
                let map = explicit.as_object().with_context(|| {
                    format!("services.{key}.environment requires explicit mapping")
                })?;
                ensure!(
                    !map.is_empty(),
                    "services.{key}.environment cannot be empty"
                );
                for (k, v) in map {
                    let s = v.as_str().with_context(|| {
                        format!("services.{key}.environment requires explicit strings")
                    })?;
                    let value =
                        if let Some(var) = s.strip_prefix("${").and_then(|s| s.strip_suffix('}')) {
                            *vars.get(var).with_context(|| {
                                format!("services.{key}.environment missing public setting")
                            })?
                        } else {
                            s
                        };
                    ensure!(
                        public(k, value),
                        "services.{key}.environment invalid public assignment"
                    );
                    merged.insert(k.clone(), value.into());
                }
            }
            if !merged.is_empty() {
                ensure!(
                    merged.len() <= 16,
                    "services.{key}.environment exceeds limit"
                );
                svc.insert("environment".into(), Value::Object(merged));
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn explicit_values_only() {
        let mut doc = serde_json::json!({"services":{"api":{"environment":{"SITE_NAME":"${SITE_NAME}"},"command":["${SITE_NAME}"]}}});
        assert!(resolve(&mut doc, "", None).is_err());
        resolve(&mut doc, "# project\nSITE_NAME=ledger-1\n", None).unwrap();
        assert_eq!(
            doc["services"]["api"]["environment"]["SITE_NAME"],
            "ledger-1"
        );
        assert_eq!(doc["services"]["api"]["command"][0], "${SITE_NAME}");
        for text in [
            "PASSWORD=hidden",
            "SITE_NAME=a\nSITE_NAME=b",
            "SITE_NAME=${LANG}",
            "LANG=$(id)",
            "LANG=unsafe value",
            "export LANG=a",
        ] {
            assert!(assignments(text).is_err());
        }
    }
}
#[cfg(test)]
mod billing {
    use super::*;
    const INPUT: &str = include_str!("../../../../validation/v0150/compose.yaml");
    const SETTINGS: &str = include_str!("../../../../validation/v0150/public.env");

    fn model(text: &str) -> Result<Value> {
        Ok(serde_json::to_value(parse_settings(text, None, SETTINGS)?)?)
    }

    #[test]
    fn credentials_and_checks_are_role_bound() {
        assert!(parse_settings(INPUT, None, "").is_err());
        let plan = model(&INPUT.replace("v0150", "v0160")).unwrap();
        let project = skifflet_client::OciProject::parse(&plan).unwrap();
        assert_eq!(project.jobs[0].uid, 70);
        assert!(project.jobs[1].wait_healthy);
        assert_eq!(project.jobs[1].options.env, ["SITE_NAME=ledger-demo"]);
        for (old, new) in [
            ("65532:65532", "0:0"),
            ("70:70", "70:71"),
            ("70:70", "postgres"),
            ("secrets: [pgpass]", "secrets: [password]"),
            ("external: true", "file: /tmp/key"),
            ("service_healthy", "service_started"),
            ("exec /skifflet-app", "cat /run/secrets/pgpass"),
            ("pg_isready", "psql"),
            ("CMD", "CMD-SHELL"),
            ("timeout: 1s", "timeout: 9s"),
        ] {
            assert!(INPUT.contains(old));
            assert!(
                model(&INPUT.replace("v0150", "v0160").replace(old, new))
                    .and_then(|m| skifflet_client::OciProject::parse(&m))
                    .is_err(),
                "{old}"
            );
        }
    }
}
#[cfg(test)]
mod files {
    use super::*;
    #[test]
    fn files_then_explicit_without_path_escape() {
        let root = std::env::temp_dir().join(format!("settings-test-{}", std::process::id()));
        std::fs::create_dir(&root).unwrap();
        std::fs::write(root.join("a.env"), "X=x\nY=y\nZ=z").unwrap();
        std::fs::write(root.join("b.env"), "X=final\nY=b").unwrap();
        std::os::unix::fs::symlink("a.env", root.join("link.env")).unwrap();
        let mut doc = serde_json::json!({"services":{"api":{"env_file":["a.env","b.env"],"environment":{"Y":"${LABEL}","Z":""}}}});
        resolve(&mut doc, "LABEL=demo", Some(&root)).unwrap();
        assert_eq!(
            doc["services"]["api"]["environment"],
            serde_json::json!({"X":"final","Y":"demo","Z":""})
        );
        for n in ["link.env", "../a.env", "/x.env", "bad", "missing.env"] {
            assert!(read_public(&root, n).is_err());
        }
        for n in ["link.env", "a.env", "b.env"] {
            std::fs::remove_file(root.join(n)).unwrap();
        }
        std::fs::remove_dir(root).unwrap();
    }
}
