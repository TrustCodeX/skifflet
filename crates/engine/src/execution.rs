//! A complete rule is the unit of authorization for the installed job profile.
use super::*;
use api::jobs::{Limits, RequestedLimits};
use std::{io::Read, os::unix::fs::OpenOptionsExt};

const DIRECTORY: &str = "/etc/skifflet-v0380";
const LIMIT: u64 = api::MAX_POLICY as u64;

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Policy {
    version: u8,
    rules: Vec<Rule>,
    #[serde(default, deserialize_with = "pins")]
    imports: Option<Vec<Binding>>,
    #[serde(default, deserialize_with = "repositories")]
    trusted_repositories: Option<Vec<String>>,
    #[serde(default)]
    pub(super) manage_images: bool,
    #[serde(skip)]
    pub(super) fingerprint: String,
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Binding {
    image: String,
    digest: String,
}

fn repositories<'de, D: serde::Deserializer<'de>>(
    d: D,
) -> std::result::Result<Option<Vec<String>>, D::Error> {
    <Vec<String> as serde::Deserialize>::deserialize(d).map(Some)
}

fn pins<'de, D: serde::Deserializer<'de>>(
    d: D,
) -> std::result::Result<Option<Vec<Binding>>, D::Error> {
    <Vec<Binding> as serde::Deserialize>::deserialize(d).map(Some)
}

#[derive(serde::Deserialize)]
#[serde(untagged)]
enum Rule {
    Exact(Exact),
    Flexible(Flexible),
    Import(Import),
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Import {
    repository: String,
    allow_tags: bool,
    #[serde(default, deserialize_with = "pin")]
    digest: Option<String>,
}

fn check_repository(repo: &str, host: &hub::Policy) -> Result<()> {
    if repo != "*" {
        ensure!(!repo.starts_with("localhost/"));
        let test = format!("{repo}@sha256:{}", "0".repeat(64));
        ensure!(host.canonical(&test)? == test);
    }
    Ok(())
}

impl Import {
    fn check(&self, host: &hub::Policy) -> Result<()> {
        check_repository(&self.repository, host)?;
        ensure!(self.digest.as_deref().is_none_or(valid_pin));
        ensure!(!self.allow_tags || (self.digest.is_none() && !host.require_digest));
        Ok(())
    }
    fn matches(&self, source: &str) -> bool {
        if let Some((repo, pin)) = source.split_once('@') {
            (self.repository == "*" || self.repository == repo)
                && self.digest.as_deref().is_none_or(|d| d == pin)
        } else {
            self.allow_tags
                && self.digest.is_none()
                && source
                    .split_once(':')
                    .is_some_and(|(repo, _)| self.repository == "*" || self.repository == repo)
        }
    }
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Exact {
    image: String,
    digest: String,
    argv: Vec<String>,
    resources: Resources,
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Flexible {
    repository: String,
    #[serde(default, deserialize_with = "pin")]
    digest: Option<String>,
    command: String,
    max_args: usize,
    max_argv_bytes: usize,
    limits: Limits,
}

// Omission is explicitly unpinned. A null value is not a digest.
fn pin<'de, D: serde::Deserializer<'de>>(d: D) -> std::result::Result<Option<String>, D::Error> {
    <String as serde::Deserialize>::deserialize(d).map(Some)
}

fn valid_pin(value: &str) -> bool {
    value.strip_prefix("sha256:").is_some_and(oci::hex)
}

impl Flexible {
    fn check(&self, host: &hub::Policy) -> Result<()> {
        ensure!(self.command == "any" && host.allow_commands);
        ensure!((1..=32).contains(&self.max_args) && (5..=1024).contains(&self.max_argv_bytes));
        ensure!(self.limits.within(Limits::default()));
        ensure!(self.digest.as_deref().is_none_or(valid_pin));
        check_repository(&self.repository, host)
    }

    fn selects(&self, source: &str, revision: &str) -> bool {
        let Some((repo, _)) = source.split_once([':', '@']) else {
            return false;
        };
        (self.repository == "*" || self.repository == repo)
            && self.digest.as_deref().is_none_or(|pin| pin == revision)
    }

    fn matches(&self, j: &Job) -> bool {
        self.selects(&j.image, &j.revision)
            && !j.argv.is_empty()
            && j.argv.len() <= self.max_args
            && serde_json::to_vec(&j.argv).is_ok_and(|bytes| bytes.len() <= self.max_argv_bytes)
            && j.resources
                == Resources {
                    limits: j.resources.limits,
                    ..Default::default()
                }
    }
}

impl Policy {
    fn parse(bytes: &[u8], host: &hub::Policy) -> Result<Self> {
        ensure!(bytes.len() as u64 <= LIMIT);
        let mut rules: Self = serde_json::from_slice(bytes)?;
        rules.fingerprint = digest(bytes);
        ensure!(rules.imports.is_some() == (rules.version == 4));
        ensure!(rules.trusted_repositories.is_some() == (rules.version == 5));
        ensure!(
            !rules.manage_images || (rules.version == 5 && host.dynamic_tags && hub::local_only())
        );
        if let Some(repos) = &rules.trusted_repositories {
            ensure!(repos.len() <= 8 && !host.require_digest);
            for (i, repo) in repos.iter().enumerate() {
                ensure!(repo != "*" && !repos[..i].contains(repo));
                check_repository(repo, host)?;
            }
        }
        if let Some(sources) = &rules.imports {
            ensure!(sources.len() <= 8);
            for (idx, b) in sources.iter().enumerate() {
                ensure!(
                    !b.image.starts_with("localhost/")
                        && host.canonical(&b.image)? == b.image
                        && valid_pin(&b.digest)
                );
                ensure!(b
                    .image
                    .split_once('@')
                    .is_none_or(|(_, pin)| pin == b.digest));
                ensure!(
                    sources[..idx]
                        .iter()
                        .all(|prev| prev.image != b.image && prev.digest != b.digest),
                    "ambiguous image binding"
                );
            }
        }
        ensure!(
            rules.rules.len() <= 32
                && (rules.version == 1
                    || rules.manage_images
                    || (matches!(rules.version, 2..=5) && !rules.rules.is_empty()))
        );
        for rule in &rules.rules {
            match (rules.version, rule) {
                (1, Rule::Exact(r)) => {
                    ensure!(host.canonical(&r.image)? == r.image);
                    ensure!(valid_pin(&r.digest) && r.resources.limits.is_host());
                    if let Some((_, pin)) = r.image.split_once('@') {
                        ensure!(pin == r.digest);
                    }
                    ensure!(Scope::Public.permits(host, &r.argv));
                    resource_options(host, &r.resources, false, "000000000000")?;
                }
                (2 | 4 | 5, Rule::Flexible(r)) => r.check(host)?,
                (3, Rule::Import(r)) => r.check(host)?,
                _ => anyhow::bail!("rule incompatible with policy version"),
            }
        }
        Ok(rules)
    }

    pub(super) fn approval(&self, source: &str) -> Option<store::Approval> {
        if let Some(pin) = self.expected(source) {
            return Some(store::Approval::Pinned(pin.into()));
        }
        let (repo, _) = source.split_once(':')?;
        self.trusted_repositories
            .as_ref()?
            .iter()
            .any(|r| r == repo)
            .then_some(store::Approval::Repository)
    }

    pub(super) fn expected(&self, source: &str) -> Option<&str> {
        self.imports
            .as_ref()?
            .iter()
            .find(|b| b.image == source)
            .map(|b| b.digest.as_str())
    }

    pub(super) fn permits_pull(&self, host: &hub::Policy, source: &str) -> bool {
        self.version == 3
            && !source.starts_with("localhost/")
            && host.canonical(source).is_ok_and(|s| s == source)
            && self
                .rules
                .iter()
                .any(|r| matches!(r,Rule::Import(i) if i.matches(source)))
    }

    pub(super) fn resolve(&self, j: &Job, request: RequestedLimits) -> Option<Limits> {
        if j.terminal.is_some() || self.expected(&j.image).is_some_and(|pin| pin != j.revision) {
            return None;
        }
        self.rules.iter().find_map(|rule| match rule {
            Rule::Exact(r)
                if r.image == j.image
                    && r.digest == j.revision
                    && r.argv == j.argv
                    && r.resources == j.resources =>
            {
                request.resolve(Limits::default()).filter(Limits::is_host)
            }
            Rule::Flexible(r) if r.matches(j) => request.resolve(r.limits),
            _ => None,
        })
    }

    pub(super) fn allows(&self, j: &Job) -> bool {
        let l = j.resources.limits;
        self.resolve(
            j,
            RequestedLimits {
                cpu_millis: Some(l.cpu_millis),
                memory_mib: Some(l.memory_mib),
                pids: Some(l.pids),
            },
        ) == Some(l)
    }
}

pub(super) fn read(host: &hub::Policy) -> Result<Policy> {
    candidate(&document(directory()?)?, host)
}

fn directory() -> Result<&'static Path> {
    let dir = Path::new(if importing() {
        "/run/skifflet-v0380"
    } else {
        DIRECTORY
    });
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
    ensure!(
        (policy.version == 3) == importing()
            && matches!(policy.version, 4 | 5) == automatic()
            && (policy.version == 5) == host.dynamic_tags,
        "wrong policy for this controller phase"
    );
    if let Some(sources) = &policy.imports {
        for b in sources {
            if let Some(entry) = hub::by_source(&b.image) {
                ensure!(
                    profile::revision(&entry.key)? == b.digest,
                    "local revision conflicts with import pin"
                );
            }
        }
    }
    if hub::local_only() {
        ensure!(
            policy
                .trusted_repositories
                .as_ref()
                .is_some_and(Vec::is_empty),
            "offline inventory cannot acquire images"
        );
    }
    for (n, rule) in policy.rules.iter().enumerate() {
        let available = match rule {
            Rule::Import(_) => true,
            Rule::Exact(r) => hub::by_source(&r.image).is_some_and(|image| {
                profile::revision(&image.key).is_ok_and(|rev| rev == r.digest)
            }),
            Rule::Flexible(r) => {
                (hub::local_only() && policy.manage_images)
                    || policy
                        .trusted_repositories
                        .iter()
                        .flatten()
                        .any(|repo| r.repository == "*" || r.repository == *repo)
                    || policy
                        .imports
                        .iter()
                        .flatten()
                        .any(|b| r.selects(&b.image, &b.digest))
                    || hub::entries().any(|image| {
                        host.canonical(&image.source)
                            .is_ok_and(|name| name == image.source)
                            && profile::revision(&image.key)
                                .is_ok_and(|rev| r.selects(&image.source, &rev))
                    })
            }
        };
        ensure!(
            available,
            "rule {} has no matching verified local image",
            n + 1
        );
    }
    Ok(policy)
}

impl Engine {
    pub(crate) fn administer_policy(&self, action: api::PolicyAction) -> Result<Value> {
        use api::PolicyAction::*;
        let host = hub::policy().context("missing host profile")?;
        ensure!(host.job_resources() && (lan::offline() || importing()));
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

    fn flexible() -> Value {
        json!({"repository":"library/alpine","command":"any","max_args":4,
            "max_argv_bytes":64,"limits":{"cpu_millis":500,"memory_mib":48,"pids":16}})
    }

    fn parse_flex(rules: Value) -> Result<Policy> {
        Policy::parse(
            &serde_json::to_vec(&json!({"version":2,"rules":rules}))?,
            &host(),
        )
    }

    #[test]
    fn selectors_use_whole_repositories_and_revisions() -> Result<()> {
        let mut j = job();
        let mut r = flexible();
        r["digest"] = json!(j.revision);
        let p = parse_flex(json!([r]))?;
        j.resources.limits = p.resolve(&j, Default::default()).unwrap();
        j.image = format!("library/alpine@{}", j.revision);
        assert!(p.allows(&j));
        j.image = "library/alpine-extra:3".into();
        assert!(!p.allows(&j));
        r["repository"] = json!("*");
        let p = parse_flex(json!([r]))?;
        // The host scope is independently checked before admission.
        assert!(p.allows(&j));
        j.revision = format!("sha256:{}", "3".repeat(64));
        assert!(!p.allows(&j));
        Ok(())
    }

    #[test]
    fn every_budget_and_attachment_must_fit_one_rule() -> Result<()> {
        let mut second = flexible();
        second["limits"] = json!({"cpu_millis":1000,"memory_mib":24,"pids":8});
        let p = parse_flex(json!([flexible(), second]))?;
        let mut j = job();
        let l = p.resolve(&j, Default::default()).unwrap();
        assert_eq!(
            l,
            Limits {
                cpu_millis: 500,
                memory_mib: 48,
                pids: 16
            }
        );
        j.resources.limits = l;
        assert!(p.allows(&j));
        j.resources.limits.cpu_millis = 750;
        assert!(!p.allows(&j));
        j.resources.limits = l;
        j.argv = vec!["sh".into(), "-c".into(), "echo ok".into()];
        assert!(p.allows(&j));
        j.argv = vec!["a".into(); 5];
        assert!(!p.allows(&j));
        j.argv = vec!["a".repeat(60)];
        assert!(p.allows(&j));
        j.argv = vec!["é".repeat(31)];
        assert!(!p.allows(&j));
        j.argv = vec!["id".into()];
        j.resources.env.push("FOO=1".into());
        assert!(!p.allows(&j));
        j.resources.env.clear();
        j.resources.detached = true;
        assert!(!p.allows(&j));
        j.resources.detached = false;
        j.terminal = Some([24, 80]);
        assert!(!p.allows(&j));
        Ok(())
    }

    #[test]
    fn flexible_documents_are_explicit_closed_and_bounded() {
        for (field, value) in [
            ("repository", json!("alpine")),
            ("repository", json!("library/*")),
            ("repository", json!("library/python")),
            ("digest", Value::Null),
            ("digest", json!("abc")),
            ("command", json!("shell")),
            ("max_args", json!(0)),
            ("max_args", json!(33)),
            ("max_argv_bytes", json!(1025)),
            ("ports", json!([])),
        ] {
            let mut r = flexible();
            r[field] = value;
            assert!(parse_flex(json!([flexible(), r])).is_err(), "{field}");
        }
        for (field, value) in [
            ("cpu_millis", 9),
            ("cpu_millis", 1001),
            ("memory_mib", 15),
            ("memory_mib", 65),
            ("pids", 3),
            ("pids", 33),
        ] {
            let mut r = flexible();
            r["limits"][field] = json!(value);
            assert!(parse_flex(json!([r])).is_err());
        }
        assert!(parse_flex(json!([rule(&job())])).is_err());
        assert!(Policy::parse(
            json!({"version":1,"rules":[flexible()]})
                .to_string()
                .as_bytes(),
            &host()
        )
        .is_err());
        let duplicate = flexible()
            .to_string()
            .replacen('{', r#"{"repository":"*","#, 1);
        let data = format!(r#"{{"version":2,"rules":[{duplicate}]}}"#);
        assert!(Policy::parse(data.as_bytes(), &host()).is_err());
    }

    fn imports(rules: Value, host: &hub::Policy) -> Result<Policy> {
        Policy::parse(
            &serde_json::to_vec(&json!({"version":3,"rules":rules}))?,
            host,
        )
    }

    #[test]
    fn import_rechecks_host_and_never_authorizes_execution() -> Result<()> {
        let mut h = host();
        let grant = imports(json!([{"repository":"*","allow_tags":true}]), &h)?;
        assert!(grant.permits_pull(&h, "library/alpine:3.22"));
        assert!(!grant.permits_pull(&h, "library/alpine-other:3.22"));
        assert!(!grant.permits_pull(&h, "alpine:3.22"));
        assert!(!grant.permits_pull(&h, "example.org/team/image:3"));
        assert!(!grant.allows(&job()));
        assert!(!parse_flex(json!([flexible()]))?.permits_pull(&h, "library/alpine:3.22"));
        h.require_digest = true;
        assert!(!grant.permits_pull(&h, "library/alpine:3.22"));
        assert!(imports(json!([{"repository":"*","allow_tags":true}]), &h).is_err());
        Ok(())
    }

    #[test]
    fn a_pin_requires_a_complete_matching_selector() -> Result<()> {
        let h: hub::Policy = serde_json::from_str(
            r#"{"repositories":["*"],"require_digest":false,"allow_defaults":false,"allow_commands":true,"allow_terminal":false,"allow_services":true}"#,
        )?;
        let pin = job().revision;
        let grant = imports(
            json!([{"repository":"team/tool","allow_tags":false,"digest":pin},
            {"repository":"other/tool","allow_tags":true}]),
            &h,
        )?;
        assert!(grant.permits_pull(&h, &format!("team/tool@{pin}")));
        assert!(grant.permits_pull(&h, "other/tool:dev"));
        assert!(!grant.permits_pull(&h, "team/tool:dev"));
        assert!(!grant.permits_pull(&h, &format!("team/tool@sha256:{}", "2".repeat(64))));
        let any = imports(json!([{"repository":"*","allow_tags":false}]), &h)?;
        assert!(any.permits_pull(&h, &format!("new/repo@{pin}")));
        assert!(!any.permits_pull(&h, &format!("localhost/repo@{pin}")));
        assert!(!any.permits_pull(&h, "new/repo:latest"));
        Ok(())
    }

    #[test]
    fn reject_ambiguous_or_mixed_import_documents() {
        let h = host();
        let good = json!({"repository":"library/alpine","allow_tags":false});
        for bad in [
            json!({"repository":"*"}),
            json!({"repository":"library/*","allow_tags":true}),
            json!({"repository":"*","allow_tags":true,"digest":job().revision}),
            json!({"repository":"*","allow_tags":false,"digest":null}),
            json!({"repository":"*","allow_tags":false,"digest":"sha256:invalid"}),
            json!({"repository":"*","allow_tags":true,"registry":"example.org"}),
            flexible(),
            rule(&job()),
        ] {
            assert!(imports(json!([good, bad]), &h).is_err());
        }
        assert!(imports(json!([]), &h).is_err());
        assert!(parse_flex(json!([good])).is_err());
        assert!(imports(json!(vec![good; 33]), &h).is_err());
    }

    #[test]
    fn trust_is_exact_and_separate_from_execution() -> Result<()> {
        let h = host();
        let j = job();
        let parse = |repos: Value| {
            Policy::parse(
                &serde_json::to_vec(
                    &json!({"version":5,"trusted_repositories":repos,"rules":[flexible()]}),
                )?,
                &h,
            )
        };
        let grant = parse(json!(["library/alpine"]))?;
        assert!(matches!(
            grant.approval(&j.image),
            Some(store::Approval::Repository)
        ));
        for source in [
            "library/alpine2:latest",
            "library/busybox:latest",
            &format!("library/alpine@{}", j.revision),
        ] {
            assert!(grant.approval(source).is_none());
        }
        assert!(parse(json!([]))?.approval(&j.image).is_none());
        for repos in [
            Value::Null,
            json!(["*"]),
            json!(["alpine"]),
            json!(["library/alpine:3.22"]),
            json!(["library/busybox"]),
            json!(["library/alpine", "library/alpine"]),
        ] {
            assert!(parse(repos).is_err());
        }
        Ok(())
    }

    #[test]
    fn automatic_policy_requires_both_decisions() -> Result<()> {
        let mut j = job();
        let pin = json!({"image":j.image,"digest":j.revision});
        let doc = json!({"version":4,"imports":[pin],"rules":[flexible()]});
        let grant = Policy::parse(&serde_json::to_vec(&doc)?, &host())?;
        assert_eq!(grant.expected(&j.image), Some(j.revision.as_str()));
        assert_eq!(grant.expected("library/alpine:latest"), None);
        assert!(!grant.permits_pull(&host(), &j.image));
        j.resources.limits = grant.resolve(&j, Default::default()).unwrap();
        assert!(grant.allows(&j));
        j.resources.limits.memory_mib = 49;
        assert!(!grant.allows(&j));
        j.resources.limits.memory_mib = 48;
        j.revision = format!("sha256:{}", "9".repeat(64));
        assert!(!grant.allows(&j));
        Ok(())
    }
    #[test]
    fn automatic_sources_are_closed_and_unambiguous() {
        let j = job();
        let pin = json!({"image":j.image,"digest":j.revision});
        let wrong = format!("sha256:{}", "9".repeat(64));
        for items in [
            json!(null),
            json!([pin, pin]),
            json!([pin,{"image":j.image,"digest":wrong}]),
            json!([pin,{"image":"library/alpine:other","digest":j.revision}]),
            json!([{"image":"alpine:3.22","digest":j.revision}]),
            json!([{"image":"library/alpine:3.22","digest":"wrong"}]),
            json!([{"image":format!("library/alpine@{wrong}"),"digest":j.revision}]),
            json!([{"image":"library/alpine:3.22","digest":j.revision,"extra":true}]),
        ] {
            let doc = json!({"version":4,"imports":items,"rules":[flexible()]});
            assert!(Policy::parse(doc.to_string().as_bytes(), &host()).is_err());
        }
        for doc in [
            json!({"version":4,"rules":[flexible()]}),
            json!({"version":2,"imports":[],"rules":[flexible()]}),
            json!({"version":4,"imports":[pin],"rules":[rule(&j)]}),
        ] {
            assert!(Policy::parse(doc.to_string().as_bytes(), &host()).is_err());
        }
    }
}
