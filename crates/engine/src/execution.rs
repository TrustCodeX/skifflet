//! A complete rule is the unit of authorization for the installed job profile.
use super::*;
use std::{io::Read, os::unix::fs::OpenOptionsExt};

const DIRECTORY: &str = "/etc/skifflet-v0320";
const LIMIT: u64 = 16384;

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
    let dir = Path::new(DIRECTORY);
    let parent = dir.symlink_metadata()?;
    ensure!(parent.is_dir() && parent.uid() == 0 && parent.mode() & 0o7777 == 0o700);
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
    Policy::parse(&bytes, host)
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
