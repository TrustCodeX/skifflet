//! Opt-in registry trust policy. Only a canonical repository and selector
//! cross the worker boundary. A user cannot choose a registry or URL.
mod site;
use super::*;
use serde::{Deserialize, Serialize};
pub use site::{boot_binding, check_controller, managed};
use std::sync::OnceLock;

const FILE: &str = "/opt/skifflet-v0380/hub.json";
static EPOCH: OnceLock<String> = OnceLock::new();
pub fn epoch() -> Option<&'static str> {
    EPOCH.get().map(String::as_str)
}
pub fn current() -> bool {
    epoch().is_some_and(|e| fs::read(FILE).is_ok_and(|b| digest(b) == e))
}
static POLICY: OnceLock<Policy> = OnceLock::new();

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Grant {
    #[serde(default)]
    pub output: Option<[u64; 2]>,
    pub users: std::collections::BTreeMap<String, u32>,
    #[serde(default)]
    pub secrets: std::collections::BTreeMap<String, String>,
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Policy {
    #[serde(skip_deserializing, skip_serializing_if = "Option::is_none")]
    pub site: Option<site::Site>,
    repositories: Vec<String>,
    pub(crate) require_digest: bool,
    #[serde(default)]
    pub(crate) dynamic_tags: bool,
    #[serde(default)]
    environment: Vec<String>,
    #[serde(default)]
    pub allow_private_network: bool,
    #[serde(default)]
    pub allow_oci_compose: bool,
    #[serde(default)]
    pub allow_stateful_compose: bool,
    #[serde(default)]
    pub allow_compose_mounts: bool,
    #[serde(default)]
    pub input_digest: Option<String>,
    #[serde(default)]
    pub ipc_image: Option<String>,
    #[serde(default)]
    pub projects: std::collections::BTreeMap<String, Grant>,
    #[serde(default)]
    pub allow_loopback_publish: bool,
    pub allow_defaults: bool,
    pub allow_commands: bool,
    pub allow_terminal: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub job_volume: Option<String>,
    #[serde(default)]
    pub job_volumes: std::collections::BTreeMap<String, String>,
    #[serde(default)]
    pub job_ports: Vec<api::jobs::Port>,
    #[serde(default)]
    pub allow_services: bool,
    #[serde(default)]
    pub allow_job_init: bool,
    #[serde(default)]
    pub allow_job_restart: bool,
}

fn component(part: &str) -> bool {
    let alnum = |b: u8| b.is_ascii_lowercase() || b.is_ascii_digit();
    let mut last = 0;
    let mut separators = 0;
    for b in part.bytes() {
        if alnum(b) {
            separators = 0;
        } else if last == 0
            || !b"._-".contains(&b)
            || (separators > 0 && (last != b || b == b'.' || (b == b'_' && separators >= 2)))
        {
            return false;
        } else {
            separators += 1;
        }
        last = b;
    }
    alnum(last)
}
fn repository(s: &str) -> bool {
    let Some((org, image)) = s.split_once('/') else {
        return false;
    };
    s.len() <= 255 && !org.contains('.') && component(org) && component(image)
}

impl Policy {
    pub fn permits(&self, cmd: &[&str]) -> bool {
        let Some(program) = cmd.first() else {
            return self.allow_defaults;
        };
        // Control flags from the historical request API must never become
        // storage or network attachments through a public image.
        self.allow_commands
            && !program.is_empty()
            && !program.starts_with("--")
            && cmd.len() <= 32
            && cmd.iter().all(|s| oci::literal(s))
            && serde_json::to_vec(cmd).is_ok_and(|v| v.len() <= 1024)
    }
    pub fn grants(&self, options: &api::Launch) -> bool {
        options.validate().is_ok()
            && (options.network.is_none() || self.allow_private_network)
            && (options.publish.is_none() || self.allow_loopback_publish)
            && options.keys().all(|key| {
                delegation::policy().is_some()
                    || self.environment.iter().any(|allowed| allowed == key)
            })
    }
    pub fn job_resources(&self) -> bool {
        self.job_volume.is_some()
            || !self.job_volumes.is_empty()
            || !self.job_ports.is_empty()
            || self.allow_services
    }
    pub fn job_target(&self, name: &str) -> Option<&str> {
        if self.job_volume.as_deref() == Some(name) {
            Some("/data")
        } else {
            self.job_volumes.get(name).map(String::as_str)
        }
    }
    pub fn job_port(&self, port: &api::jobs::Port) -> bool {
        self.allow_private_network
            && self.allow_loopback_publish
            && (self.job_ports.contains(port)
                || (self.job_volume.is_some() && port.host == 18080 && port.target == 8080))
    }
    fn checked(self) -> Result<Self> {
        ensure!(
            (!self.allow_job_init && !self.allow_job_restart) || self.allow_services,
            "standalone lifecycle grants require services"
        );
        if self.job_resources() {
            ensure!(
                !self.allow_terminal && !self.allow_oci_compose && self.allow_commands,
                "dedicated standalone profile required"
            );
            ensure!(
                self.job_volumes.len() <= 2
                    && self
                        .job_volumes
                        .iter()
                        .all(|(name, target)| volume::valid(name)
                            && matches!(target.as_str(), "/data" | "/assets"))
            );
            ensure!(
                self.job_ports.len() <= 4
                    && self
                        .job_ports
                        .iter()
                        .all(|p| p.host >= 1024 && p.target >= 1024 && self.job_port(p))
            );
        }
        if let Some(name) = &self.job_volume {
            ensure!(
                volume::valid(name)
                    && self.job_volumes.is_empty()
                    && self.job_ports.is_empty()
                    && !self.allow_services,
                "invalid standalone resource grant"
            );
        }
        ensure!(
            !self.allow_compose_mounts || self.allow_stateful_compose,
            "mounts require stateful Compose"
        );
        for (hash, grant) in &self.projects {
            ensure!(
                oci::hex(hash)
                    && (self.allow_compose_mounts || self.site.is_some())
                    && !grant.users.is_empty()
                    && grant.users.values().all(|u| (1..=65532).contains(u))
                    && grant.secrets.values().all(|v| !v.is_empty()
                        && v.len() <= 32
                        && v.bytes().all(|b| b.is_ascii_alphanumeric())),
                "invalid project grant"
            );
        }
        for digest in [&self.input_digest, &self.ipc_image].into_iter().flatten() {
            ensure!(
                self.allow_compose_mounts
                    && digest.len() == 64
                    && digest
                        .bytes()
                        .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase()),
                "invalid mount grant"
            );
        }
        ensure!(
            !self.allow_stateful_compose || self.allow_oci_compose,
            "stateful Compose requires OCI Compose"
        );
        ensure!(
            !self.allow_oci_compose || self.allow_private_network,
            "Compose requires private networking"
        );
        ensure!(
            !self.allow_loopback_publish || self.allow_private_network,
            "publication requires private networking"
        );
        ensure!(
            self.environment.len() <= 32 && self.environment.iter().all(|k| api::valid_name(k)),
            "invalid environment policy"
        );
        ensure!(
            (1..=32).contains(&self.repositories.len())
                && (self.repositories == ["*"] || self.repositories.iter().all(|s| repository(s))),
            "invalid repository policy"
        );
        Ok(self)
    }
    pub fn canonical(&self, input: &str) -> Result<String> {
        ensure!(input.len() <= 400);
        if let Some(d) = delegation::policy() {
            ensure!(d.image(input));
            return Ok(input.to_owned());
        }
        let input = input.strip_prefix("docker.io/").unwrap_or(input);
        let (name, suffix) = if let Some((name, d)) = input.split_once("@sha256:") {
            ensure!(
                d.len() == 64
                    && d.bytes()
                        .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase()),
                "invalid digest"
            );
            (name, format!("@sha256:{d}"))
        } else {
            ensure!(!self.require_digest, "platform digest required");
            let (name, tag) = input.split_once(':').unwrap_or((input, "latest"));
            ensure!(
                (1..=128).contains(&tag.len())
                    && tag
                        .bytes()
                        .enumerate()
                        .all(|(i, b)| b.is_ascii_alphanumeric()
                            || b == b'_'
                            || (i > 0 && b".-".contains(&b))),
                "invalid tag"
            );
            (name, format!(":{tag}"))
        };
        let repo = if name.contains('/') {
            name.to_owned()
        } else {
            format!("library/{name}")
        };
        ensure!(
            repository(&repo) && self.repositories.iter().any(|s| s == "*" || *s == repo),
            "repository denied"
        );
        let reference = format!("{repo}{suffix}");
        ensure!(
            self.site.as_ref().is_none_or(|s| s.image == reference),
            "image not pinned"
        );
        Ok(reference)
    }
}
fn decode(bytes: &[u8]) -> Result<Policy> {
    if let Ok(file) = serde_json::from_slice::<site::File>(bytes) {
        return file.hosted_site.policy();
    }
    serde_json::from_slice::<Policy>(bytes)?.checked()
}

pub fn load() -> Result<()> {
    let file = Path::new(FILE);
    let m = match file.symlink_metadata() {
        Ok(m) => m,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(()),
        Err(e) => return Err(e.into()),
    };
    let parent = file.parent().unwrap().symlink_metadata()?;
    ensure!(parent.is_dir() && parent.uid() == 0 && parent.mode() & 0o022 == 0);
    ensure!(
        m.is_file()
            && m.uid() == 0
            && m.gid() == 0
            && m.mode() & 0o7777 == 0o444
            && m.nlink() == 1
            && m.len() <= 16384,
        "untrusted Hub policy"
    );
    let bytes = fs::read(file)?;
    let p = if cfg!(feature = "cloud-lab")
        && serde_json::from_slice::<Value>(&bytes)?
            .get("client_uid")
            .is_some()
    {
        delegation::decode(&bytes)?
    } else {
        decode(&bytes)?
    };
    ensure!(EPOCH.set(digest(bytes)).is_ok());
    ensure!(POLICY.set(p).is_ok());
    Ok(())
}
pub fn check_delegated_image(cfg: &Value) -> Result<()> {
    site::Site {
        project: String::new(),
        image: String::new(),
    }
    .check_image(cfg)
}
pub fn hosted() -> Option<&'static site::Site> {
    policy()?.site.as_ref()
}
pub fn policy() -> Option<&'static Policy> {
    POLICY.get()
}

// Readers take bounded owned snapshots. No reference can outlive a recycled slot.
static INVENTORY: std::sync::Mutex<Vec<Entry>> = std::sync::Mutex::new(Vec::new());
#[derive(Clone)]
pub struct Entry {
    pub key: String,
    pub source: String,
    pub admission: oci::Admission,
}
pub fn inventory_len() -> usize {
    INVENTORY.lock().unwrap().len()
}
pub fn entries() -> impl Iterator<Item = Entry> {
    INVENTORY.lock().unwrap().clone().into_iter()
}
pub fn by_key(key: &str) -> Option<Entry> {
    INVENTORY
        .lock()
        .unwrap()
        .iter()
        .find(|e| e.key == key)
        .cloned()
}
pub fn by_source(input: &str) -> Option<Entry> {
    let canonical = policy()?.canonical(input).ok()?;
    if dynamic() {
        return by_key(tags().ok()?.get(&canonical)?);
    }
    INVENTORY
        .lock()
        .unwrap()
        .iter()
        .find(|e| e.source == canonical)
        .cloned()
}
pub fn local_only() -> bool {
    env::var_os("SKIFFLET_LOCAL_IMAGES").is_some()
}
pub fn dynamic() -> bool {
    policy().is_some_and(|p| p.dynamic_tags)
}

fn repository_of(source: &str) -> Option<&str> {
    source
        .split_once(':')
        .filter(|_| !source.contains('@'))
        .map(|(repo, _)| repo)
}

pub fn same_repository(left: &str, right: &str) -> bool {
    repository_of(left).is_some_and(|repo| Some(repo) == repository_of(right))
}

// A saved job owns its manifest, even if another pull has moved its tag.
pub fn for_job(source: &str, revision: &str) -> Option<Entry> {
    if !dynamic() {
        return by_source(source);
    }
    let entry = by_key(&format!("oci@{revision}"))?;
    same_repository(&entry.source, source).then_some(entry)
}

pub(crate) type Tags = std::collections::BTreeMap<String, String>;
fn validate_tags(bindings: &Tags) -> Result<()> {
    ensure!(bindings.len() <= 32);
    let host = policy().context("missing policy")?;
    for (source, key) in bindings {
        let entry = by_key(key).context("unknown tag revision")?;
        ensure!(host.canonical(source)? == *source && same_repository(source, &entry.source));
    }
    Ok(())
}

pub fn tags() -> Result<Tags> {
    let file = Path::new(BASE).join("tags.json");
    let m = file.symlink_metadata()?;
    ensure!(
        m.is_file()
            && m.uid() == 0
            && m.nlink() == 1
            && m.mode() & 0o7777 == 0o400
            && m.len() <= 16384
    );
    let raw = fs::read(file)?;
    let bindings: Tags = serde_json::from_slice(&raw)?;
    ensure!(
        serde_json::to_vec(&bindings)? == raw,
        "noncanonical tag index"
    );
    validate_tags(&bindings)?;
    Ok(bindings)
}

// The controller is the only writer. Unbound content from an interrupted
// publication remains invisible to tag resolution, including on restore.
pub fn bind(source: &str, key: String) -> Result<()> {
    let mut bindings = tags()?;
    bindings.insert(source.into(), key);
    save_tags(&bindings)
}

pub fn save_tags(bindings: &Tags) -> Result<()> {
    use std::io::Write;
    use std::os::unix::fs::OpenOptionsExt;
    validate_tags(bindings)?;
    let data = serde_json::to_vec(&bindings)?;
    ensure!(data.len() <= 16384);
    let dir = Path::new(BASE);
    let nonce = fs::read_to_string("/proc/sys/kernel/random/uuid")?;
    let tmp = dir.join(format!(".tags-{}", nonce.trim()));
    let mut f = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o400)
        .open(&tmp)?;
    let result = (|| -> Result<()> {
        f.write_all(&data)?;
        f.sync_all()?;
        fs::rename(&tmp, dir.join("tags.json"))?;
        fs::File::open(dir)?.sync_all()?;
        Ok(())
    })();
    if result.is_err() {
        let _ = fs::remove_file(tmp);
    }
    result
}

pub fn register(entry: Entry) -> Result<()> {
    let mut inventory = INVENTORY.lock().unwrap();
    for old in inventory.iter() {
        if (!dynamic() && old.source == entry.source) || old.key == entry.key {
            ensure!(
                old.key == entry.key
                    && old.source == entry.source
                    && old.admission.tree == entry.admission.tree
                    && old.admission.size == entry.admission.size,
                "immutable Hub binding changed"
            );
            return Ok(());
        }
    }
    let limit = delegation::policy().map_or(8, |d| d.image_limit());
    ensure!(inventory.len() < limit, "public image limit");
    inventory.push(entry);
    Ok(())
}

pub fn forget_delegated(key: &str) -> Result<()> {
    ensure!(delegation::policy().is_some());
    let mut inventory = INVENTORY.lock().unwrap();
    let i = inventory
        .iter()
        .position(|e| e.key == key)
        .context("unknown image")?;
    inventory.remove(i);
    Ok(())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Record {
    source: String,
    response: String,
    tree: String,
}

const MANIFEST: &str = "application/vnd.oci.image.manifest.v1+json";
const SCHEMA2: &str = "application/vnd.docker.distribution.manifest.v2+json";
const INDEX: &str = "application/vnd.oci.image.index.v1+json";
const LIST: &str = "application/vnd.docker.distribution.manifest.list.v2+json";

fn select(raw: &str, source: &str) -> Result<(String, u64)> {
    ensure!(raw.len() <= 262144);
    let doc: Value = serde_json::from_str(raw)?;
    ensure!(doc["schemaVersion"] == 2);
    let pinned = source.split_once("@sha256:").map(|(_, hash)| hash);
    let (hash, size) = match doc["mediaType"].as_str() {
        Some(MANIFEST | SCHEMA2) => (digest(raw), raw.len() as u64),
        Some(INDEX | LIST) => {
            ensure!(pinned.is_none(), "platform manifest required");
            let platform = json!({"os":"linux","architecture":"amd64"});
            let mut items = doc["manifests"]
                .as_array()
                .context("index")?
                .iter()
                .filter(|m| m["platform"] == platform);
            let d = items.next().context("no platform")?;
            ensure!(
                items.next().is_none()
                    && matches!(d["mediaType"].as_str(), Some(MANIFEST | SCHEMA2))
            );
            (
                d["digest"]
                    .as_str()
                    .and_then(|s| s.strip_prefix("sha256:"))
                    .context("missing manifest")?
                    .to_string(),
                d["size"].as_u64().context("missing size")?,
            )
        }
        _ => anyhow::bail!("unsupported manifest"),
    };
    ensure!(oci::hex(&hash) && (1..=65536).contains(&size) && pinned.is_none_or(|h| h == hash));
    Ok((hash, size))
}

pub fn read(path: &Path) -> Result<Entry> {
    let file = path.join("index.json");
    let m = file.symlink_metadata()?;
    ensure!(m.is_file() && m.uid() == 0 && m.mode() & 0o7777 == 0o400 && m.len() <= 600000);
    let record: Record = serde_json::from_slice(&fs::read(file)?)?;
    let p = policy().context("missing Hub policy")?;
    ensure!(p.canonical(&record.source)? == record.source && oci::hex(&record.tree));
    let (hash, size) = select(&record.response, &record.source)?;
    Ok(Entry {
        key: format!("oci@sha256:{hash}"),
        source: record.source,
        admission: oci::Admission::public(hash, size, record.tree),
    })
}

pub fn restore() -> Result<()> {
    let root = Path::new(BASE).join("images");
    if policy().is_none() || !root.try_exists()? {
        return Ok(());
    }
    private(&root)?;
    for dir in fs::read_dir(root)? {
        let dir = dir?;
        if dir.file_name().as_encoded_bytes().starts_with(b".") {
            continue;
        }
        private(&dir.path())?;
        let entry = read(&dir.path())?;
        ensure!(
            dir.file_name() == std::ffi::OsStr::new(&format!("oci-{}", entry.admission.manifest))
        );
        register(entry)?;
    }
    if dynamic() {
        tags()?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn aliases_never_cross_repository_or_reference_kind() {
        assert!(same_repository("library/alpine:a", "library/alpine:b"));
        for other in [
            "library/alpine2:b",
            "library/busybox:a",
            "library/alpine@sha256:abc",
            "alpine:a",
        ] {
            assert!(!same_repository("library/alpine:a", other));
        }
    }
    #[test]
    fn verify_source_before_accepting_a_pin() {
        let d = json!({"schemaVersion":2,"mediaType":SCHEMA2}).to_string();
        assert!(select(&d, &format!("repo@sha256:{}", digest(&d))).is_ok());
        assert!(select(&d, &format!("repo@sha256:{}", "0".repeat(64))).is_err());
        let desc = json!({"platform":{"os":"linux","architecture":"amd64"},"mediaType":MANIFEST,"digest":format!("sha256:{}","a".repeat(64)),"size":1022});
        let index = json!({"schemaVersion":2,"mediaType":INDEX,"manifests":[desc,desc]});
        assert!(select(&index.to_string(), "repo:latest").is_err());
    }
    #[test]
    fn service_policy_is_separate_from_terminal_and_compose() {
        let mut policy = sample();
        policy.allow_services = true;
        policy.allow_terminal = true;
        assert!(policy.checked().is_err());
        let mut policy = sample();
        policy.job_volumes.insert("bad".into(), "/etc".into());
        assert!(policy.checked().is_err());
        let mut policy = sample();
        policy.job_ports.push(api::jobs::Port {
            host: 18080,
            target: 8080,
        });
        assert!(policy.checked().is_err());
    }
    #[test]
    fn command_grants_are_independent() {
        let mut p = sample();
        assert!(!p.permits(&[]) && !p.permits(&["sh"]) && !p.allow_terminal);
        p.allow_defaults = true;
        assert!(p.permits(&[]) && !p.permits(&["echo"]));
        p.allow_defaults = false;
        p.allow_commands = true;
        assert!(p.permits(&["echo", "one two", "--json", "$(id)"]));
        assert!(p.permits(&["sh", "-c", "id -u"]));
        assert!(!p.permits(&[]) && !p.allow_terminal);
        for bad in [
            "--volume",
            "--network",
            "--bind",
            "--writable-root",
            "",
            "x\n",
        ] {
            assert!(!p.permits(&[bad]));
        }
        assert!(!p.permits(&["echo"; 33]));
        assert!(!p.permits(&["echo", &"x".repeat(257)]));
        assert!(!p.permits(&["x".repeat(255).as_str(); 5]));
    }
    fn sample() -> Policy {
        Policy {
            site: None,
            environment: vec![],
            repositories: vec!["*".into()],
            dynamic_tags: false,
            require_digest: false,
            allow_private_network: false,
            allow_oci_compose: false,
            allow_stateful_compose: false,
            allow_compose_mounts: false,
            input_digest: None,
            ipc_image: None,
            projects: Default::default(),
            allow_loopback_publish: false,
            allow_defaults: false,
            allow_commands: false,
            allow_terminal: false,
            job_volume: None,
            job_volumes: Default::default(),
            job_ports: vec![],
            allow_services: false,
            allow_job_init: false,
            allow_job_restart: false,
        }
    }
    #[test]
    fn publication_requires_two_grants() {
        let mut policy = sample();
        let mut o = api::Launch {
            network: Some("private".into()),
            name: Some("api".into()),
            ..Default::default()
        };
        assert!(!policy.grants(&o));
        policy.allow_private_network = true;
        assert!(policy.grants(&o));
        o.publish = Some("127.0.0.1:18080:8080".into());
        assert!(!policy.grants(&o));
        policy.allow_loopback_publish = true;
        assert!(policy.grants(&o));
        o.network = None;
        assert!(!policy.grants(&o));
    }
    #[test]
    fn names_are_confined_to_the_public_registry() {
        let p = sample();
        for s in [
            "alpine",
            "alpine:latest",
            "docker.io/library/alpine",
            "library/alpine:latest",
        ] {
            assert_eq!(p.canonical(s).unwrap(), "library/alpine:latest");
        }
        assert_eq!(
            p.canonical("docker.io/acme/demo_app:V1.2").unwrap(),
            "acme/demo_app:V1.2"
        );
        for s in [
            "",
            "x/",
            "/bin",
            "x/y/z",
            "x:",
            "x:-a",
            "x:y?",
            "x/../z",
            "x%2fy",
            "x@y",
            "x@sha256:ab",
            "a.b/app",
            "http://x/y",
            "x:5000/y",
            "x:1:2",
            "Bad/repo",
            "a b",
            "a//b",
            "x:tag\n",
            "a/..",
        ] {
            assert!(p.canonical(s).is_err(), "{s}");
        }
    }
    #[test]
    fn exact_repository_and_platform_pin() {
        let p = Policy {
            repositories: vec!["team/tool".into()],
            require_digest: true,
            ..sample()
        }
        .checked()
        .unwrap();
        let d = "a".repeat(64);
        assert!(p.canonical("team/tool:latest").is_err());
        assert!(p.canonical(&format!("team/tool@sha256:{d}")).is_ok());
        assert!(p.canonical(&format!("other/tool@sha256:{d}")).is_err());
        assert!(Policy {
            repositories: vec!["*".into(), "team/tool".into()],
            ..sample()
        }
        .checked()
        .is_err());
        let mut invalid = serde_json::to_value(sample()).unwrap();
        invalid["privileged"] = json!(true);
        assert!(serde_json::from_value::<Policy>(invalid).is_err());
    }
}
