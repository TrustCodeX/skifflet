//! A complete rule is the unit of authorization for the installed job profile.
use super::*;
use std::{io::Read, os::unix::fs::OpenOptionsExt};

const DIRECTORY: &str = "/etc/skifflet-v0330";
const LIMIT: u64 = api::MAX_POLICY as u64;

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Policy {
    version: u8,
    rules: Vec<Rule>,
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Rule {
    image: String,
    digest: String,
    argv: Vec<String>,
    resources: Resources,
}

impl Policy {
    fn parse(bytes: &[u8], host: &hub::Policy) -> Result<Self> {
        ensure!(bytes.len() as u64 <= LIMIT);
        let rules: Self = serde_json::from_slice(bytes)?;
        ensure!(rules.version == 1 && rules.rules.len() <= 32);
        for r in &rules.rules {
            ensure!(host.canonical(&r.image)? == r.image);
            ensure!(r.digest.strip_prefix("sha256:").is_some_and(oci::hex));
            if let Some((_, pin)) = r.image.split_once('@') {
                ensure!(pin == r.digest);
            }
            ensure!(Scope::Public.permits(host, &r.argv));
            // The actual job will get a fresh network name derived from its ID.
            resource_options(host, &r.resources, false, "000000000000")?;
        }
        Ok(rules)
    }

    pub(super) fn allows(&self, j: &Job) -> bool {
        j.terminal.is_none()
            && self.rules.iter().any(|r| {
                r.image == j.image
                    && r.digest == j.revision
                    && r.argv == j.argv
                    && r.resources == j.resources
            })
    }
}

pub(super) fn read(host: &hub::Policy) -> Result<Policy> {
    candidate(&document(directory()?)?, host)
}

fn directory() -> Result<&'static Path> {
    let dir = Path::new(DIRECTORY);
    let parent = dir.symlink_metadata()?;
    ensure!(parent.is_dir() && parent.uid() == 0 && parent.mode() & 0o7777 == 0o700);
    Ok(dir)
}

fn document(dir: &Path) -> Result<Vec<u8>> {
    let file = fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(dir.join("execution.json"))?;
    let m = file.metadata()?;
    ensure!(
        m.is_file()
            && m.uid() == 0
            && m.mode() & 0o7777 == 0o400
            && m.nlink() == 1
            && m.len() <= LIMIT
    );
    let mut bytes = Vec::new();
    file.take(LIMIT + 1).read_to_end(&mut bytes)?;
    Ok(bytes)
}

// Only the controller writes here. Its event loop serializes this operation
// with creation, start and replacement. No caller supplies a server path.
fn publish(dir: &Path, bytes: &[u8]) -> Result<()> {
    use std::io::Write;
    let stage = dir.join(format!(".candidate-{}", uuid()?));
    let mut file = fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .mode(0o400)
        .open(&stage)?;
    let result = (|| -> Result<()> {
        file.write_all(bytes)?;
        file.sync_all()?;
        fs::rename(&stage, dir.join("execution.json"))?;
        fs::File::open(dir)?.sync_all()?;
        Ok(())
    })();
    if result.is_err() {
        let _ = fs::remove_file(&stage);
    }
    result
}

fn candidate(bytes: &[u8], host: &hub::Policy) -> Result<Policy> {
    let policy = Policy::parse(bytes, host)?;
    for (n, r) in policy.rules.iter().enumerate() {
        let image = hub::by_source(&r.image)
            .with_context(|| format!("rule {} references an unavailable image", n + 1))?;
        ensure!(
            profile::revision(&image.key)? == r.digest,
            "rule {} has a different local digest",
            n + 1
        );
    }
    Ok(policy)
}

impl Engine {
    pub(crate) fn administer_policy(&self, action: api::PolicyAction) -> Result<Value> {
        use api::PolicyAction::*;
        let host = hub::policy().context("missing host profile")?;
        ensure!(host.job_resources() && lan::offline());
        let dir = directory()?;
        let path = dir.join("execution.json");
        if matches!(action, Revoke {}) {
            match fs::remove_file(path) {
                Ok(()) => fs::File::open(dir)?.sync_all()?,
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => (),
                Err(e) => return Err(e.into()),
            }
            return Ok(json!({"outcome":"ok","state":"locked","rules":0}));
        }
        ensure!(hub::current(), "host profile changed");
        let (bytes, kind) = match action {
            Show {} => {
                if matches!(path.symlink_metadata(), Err(e) if e.kind()==std::io::ErrorKind::NotFound)
                {
                    return Ok(json!({"outcome":"ok","state":"locked","rules":0}));
                }
                let Ok(bytes) = document(dir) else {
                    return Ok(
                        json!({"outcome":"rejected","state":"invalid","reason":"unsafe or unreadable active policy"}),
                    );
                };
                (bytes, "active")
            }
            Validate { document } => (document.into_bytes(), "valid"),
            Apply { document } => (document.into_bytes(), "applied"),
            Revoke {} => unreachable!(),
        };
        let policy = match candidate(&bytes, host) {
            Ok(p) => p,
            Err(err) => {
                return Ok(json!({"outcome":"rejected","state":"invalid","reason":err.to_string()}))
            }
        };
        let mut result =
            json!({"outcome":"ok","state":kind,"rules":policy.rules.len(),"sha256":digest(&bytes)});
        if kind == "active" {
            result["policy"] = serde_json::from_slice(&bytes)?;
        } else if kind == "applied" {
            publish(dir, &bytes)?;
        }
        Ok(result)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn host() -> hub::Policy {
        serde_json::from_value(json!({"repositories":["library/alpine"],
            "require_digest":false, "allow_defaults":false, "allow_commands":true,
            "allow_terminal":false, "allow_services":true}))
        .unwrap()
    }

    fn job() -> Job {
        Job {
            id: "a".repeat(64),
            name: "demo".into(),
            image: "library/alpine:3.22".into(),
            revision: format!("sha256:{}", "1".repeat(64)),
            argv: vec!["id".into()],
            terminal: None,
            resources: Resources::default(),
            life: Lifecycle::default(),
            created: 0,
            invocation: None,
        }
    }

    fn rule(j: &Job) -> Value {
        json!({"image":j.image,"digest":j.revision,"argv":j.argv,"resources":j.resources})
    }

    #[test]
    fn publication_replaces_whole_file_and_cleans_failed_stage() -> Result<()> {
        let dir = std::env::temp_dir().join(format!("skifflet-policy-{}", uuid()?));
        fs::create_dir(&dir)?;
        let active = dir.join("execution.json");
        publish(&dir, b"first")?;
        let mut old = fs::File::open(&active)?;
        publish(&dir, b"second")?;
        let mut bytes = vec![];
        old.read_to_end(&mut bytes)?;
        assert_eq!(bytes, b"first");
        assert_eq!(fs::read(&active)?, b"second");
        assert_eq!(active.metadata()?.mode() & 0o7777, 0o400);
        fs::remove_file(&active)?;
        fs::create_dir(&active)?;
        assert!(publish(&dir, b"failed").is_err());
        assert_eq!(fs::read_dir(&dir)?.count(), 1);
        fs::remove_dir(active)?;
        fs::remove_dir(dir)?;
        Ok(())
    }

    #[test]
    fn rules_never_compose_permissions() {
        let mut j = job();
        let mut second = job();
        second.argv = vec!["true".into()];
        second.resources.detached = true;
        let doc = json!({"version":1,"rules":[rule(&j),rule(&second)]});
        let p = Policy::parse(&serde_json::to_vec(&doc).unwrap(), &host()).unwrap();
        assert!(p.allows(&j) && p.allows(&second));
        j.resources.detached = true;
        assert!(!p.allows(&j));
        j.resources.detached = false;
        j.argv.push("-u".into());
        assert!(!p.allows(&j));
        j.argv.pop();
        j.terminal = Some([24, 80]);
        assert!(!p.allows(&j));
        j.terminal = None;
        j.revision = format!("sha256:{}", "2".repeat(64));
        assert!(!p.allows(&j));
    }

    #[test]
    fn invalid_siblings_invalidate_the_entire_document() {
        for (field, value) in [
            ("digest", json!("sha256:123")),
            ("image", json!("alpine:3.22")),
            ("argv", json!([])),
            ("unexpected", json!(true)),
            (
                "resources",
                json!({"env":[],"ports":[],"volumes":[],"detached":true,"init":true}),
            ),
        ] {
            let mut bad = rule(&job());
            bad[field] = value;
            let doc = json!({"version":1,"rules":[rule(&job()),bad]});
            assert!(Policy::parse(&serde_json::to_vec(&doc).unwrap(), &host()).is_err());
        }
    }

    #[test]
    fn document_is_closed_and_bounded() {
        let p = host();
        for data in [
            r#"{"version":2,"rules":[]}"#,
            r#"{"version":1,"version":1,"rules":[]}"#,
            r#"{"version":1,"rules":[],"fallback":true}"#,
            "{}",
        ] {
            assert!(Policy::parse(data.as_bytes(), &p).is_err());
        }
        let wide = json!({"version":1,"rules":vec![rule(&job());33]});
        assert!(Policy::parse(&serde_json::to_vec(&wide).unwrap(), &p).is_err());
        let mut data = br#"{"version":1,"rules":[]}"#.to_vec();
        assert!(!Policy::parse(&data, &p).unwrap().allows(&job()));
        data.resize(LIMIT as usize + 1, b' ');
        assert!(Policy::parse(&data, &p).is_err());
    }
}
