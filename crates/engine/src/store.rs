//! One immutable directory per pinned manifest. Only the controller publishes it.
use super::*;
use std::collections::BTreeMap;
use std::os::unix::fs::{lchown, PermissionsExt};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

const UID: u32 = 65531;
const WORKER: &str = "/opt/skifflet-v0380/prepare.py";
const OFFLINE: &str = "/opt/skifflet-v0380/blobs";

pub fn tag(name: &str) -> Result<String> {
    if let Some(e) = hub::by_key(name) {
        return Ok(e.source.clone());
    }
    if let Some(a) = oci::find(name) {
        return Ok(a.hub.as_ref().context("digest only")?.reference());
    }
    Ok(format!("{name}:{}", profile::pin(name, "tag")?))
}

pub fn is_tag(name: &str, reference: &str) -> bool {
    if oci::find(name).is_some() {
        return oci::tagged(reference).as_deref() == Some(name);
    }
    tag(name).is_ok_and(|t| t == reference)
}

pub fn resolve(reference: &str) -> Option<String> {
    if hub::policy().is_some() {
        // Public names (including the repository "oci") take precedence
        // over the historical local digest spelling.
        return oci::tagged(reference).or_else(|| oci::reference(reference).map(str::to_owned));
    }
    if let Some(name) = oci::reference(reference)
        .map(str::to_owned)
        .or_else(|| oci::tagged(reference))
    {
        return Some(name);
    }
    profile::NAMES
        .into_iter()
        .find(|name| {
            reference == *name
                || tag(name).is_ok_and(|t| t == reference)
                || profile::revision(name).is_ok_and(|pin| reference == format!("{name}@{pin}"))
        })
        .map(str::to_owned)
}

pub fn retire(name: &str) -> Result<()> {
    // Only this single controller publishes, admits and retires roots.
    let id = fs::read_to_string("/proc/sys/kernel/random/uuid")?;
    let retired = store().join(format!(".retired-{}", id.trim()));
    fs::rename(location(name)?, &retired)?;
    fs::File::open(store())?.sync_all()?;
    fs::remove_dir_all(retired)?;
    fs::File::open(store())?.sync_all()?;
    Ok(())
}

fn store() -> PathBuf {
    Path::new(BASE).join("images")
}
pub fn location(name: &str) -> Result<PathBuf> {
    let hash = profile::pin(name, "manifest")?;
    Ok(store().join(if oci::find(name).is_some() {
        format!("oci-{hash}")
    } else {
        hash
    }))
}

fn blob(path: &Path, key: &str, size: u64) -> Result<Vec<u8>> {
    ensure!(
        key.len() == 64
            && key.bytes().all(|b| b.is_ascii_hexdigit())
            && (1..=if hub::policy().is_some() {
                128 << 20
            } else {
                21 << 20
            })
                .contains(&size)
    );
    let file = path.join(key);
    let m = file.symlink_metadata()?;
    ensure!(m.is_file() && m.uid() == 0 && m.mode() & 0o777 == 0o400 && m.len() == size);
    let data = fs::read(file)?;
    ensure!(digest(&data) == key, "blob integrity");
    Ok(data)
}

fn check_index(index: &Value, name: &str) -> Result<()> {
    ensure!(
        index["schemaVersion"] == 2
            && index["mediaType"] == "application/vnd.oci.image.index.v1+json"
    );
    let platform = json!({"os":"linux","architecture":"amd64"});
    let mut matches = index["manifests"]
        .as_array()
        .context("index")?
        .iter()
        .filter(|v| v["platform"] == platform);
    let desc = matches.next().context("missing platform")?;
    let pins: Value = serde_json::from_str(include_str!("../images.json"))?;
    ensure!(
        matches.next().is_none()
            && desc["mediaType"] == "application/vnd.oci.image.manifest.v1+json"
            && desc["size"].as_u64()
                == oci::find(name)
                    .map(|a| a.size)
                    .or_else(|| pins[name]["size"].as_u64())
            && desc["digest"] == profile::revision(name)?,
        "unreviewed platform manifest"
    );
    Ok(())
}

fn has_index(path: &Path, name: &str) -> Result<bool> {
    if let Some(e) = hub::by_key(name) {
        let here = hub::read(path)?;
        ensure!(
            here.key == e.key
                && here.source == e.source
                && here.admission.tree == e.admission.tree
                && here.admission.size == e.admission.size
        );
        return Ok(true);
    }
    let file = path.join("index.json");
    let m = match file.symlink_metadata() {
        Ok(m) => m,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(false),
        Err(e) => return Err(e.into()),
    };
    ensure!(m.is_file() && m.uid() == 0 && m.mode() & 0o777 == 0o400 && m.len() <= 262144);
    check_index(&serde_json::from_slice(&fs::read(file)?)?, name)?;
    Ok(true)
}

pub fn bound_tag(name: &str) -> Result<Option<String>> {
    if hub::dynamic() && hub::by_key(name).is_some() {
        ensure!(has_index(&location(name)?, name)?);
        return Ok(hub::tags()?
            .into_iter()
            .find_map(|(tag, key)| (key == name).then_some(tag)));
    }
    Ok(if has_index(&location(name)?, name)? {
        Some(tag(name)?)
    } else {
        None
    })
}

// Admission already checked the full layer chain. Recheck only the
// content-addressed manifest and config for each reader snapshot.
pub fn summary(name: &str) -> Result<(String, u64)> {
    let path = location(name)?;
    private(&path)?;
    let pin = profile::pin(name, "manifest")?;
    let size = path.join(&pin).symlink_metadata()?.len();
    ensure!(size <= 1024 * 1024);
    let manifest: Value = serde_json::from_slice(&blob(&path, &pin, size)?)?;
    metadata(&path, &manifest)?;
    let id = manifest["config"]["digest"]
        .as_str()
        .context("config")?
        .to_owned();
    let mut compressed = 0u64;
    for layer in manifest["layers"].as_array().context("layers")? {
        compressed = compressed
            .checked_add(layer["size"].as_u64().context("layer size")?)
            .context("layer total")?;
    }
    Ok((id, compressed))
}

fn verified_manifest(path: &Path, name: &str) -> Result<Value> {
    private(path)?;
    let pin = profile::pin(name, "manifest")?;
    let pins: Value = serde_json::from_str(include_str!("../images.json"))?;
    let size = match oci::find(name) {
        Some(a) => a.size,
        None => pins[name]["size"].as_u64().context("size")?,
    };
    content(path, &pin, size, has_index(path, name)?)
}
fn content(path: &Path, pin: &str, size: u64, index: bool) -> Result<Value> {
    let manifest: Value = serde_json::from_slice(&blob(path, pin, size)?)?;
    // The exact pinned manifest authenticates the complete descriptor chain. The unprivileged
    // worker checks the diff ID. The controller independently checks the final tree.
    let layers = manifest["layers"].as_array().context("layers")?;
    ensure!((1..=if hub::policy().is_some() { 16 } else { 8 }).contains(&layers.len()));
    if hub::policy().is_some() {
        let mut remaining = 128u64 << 20;
        for layer in layers {
            remaining = remaining
                .checked_sub(layer["size"].as_u64().context("layer size")?)
                .context("compressed budget")?;
        }
    }
    for desc in std::iter::once(&manifest["config"]).chain(layers) {
        let key = desc["digest"]
            .as_str()
            .and_then(|x| x.strip_prefix("sha256:"))
            .context("descriptor")?;
        blob(path, key, desc["size"].as_u64().context("size")?)?;
    }
    ensure!(fs::read_dir(path)?.count() == 3 + layers.len() + usize::from(index));
    Ok(manifest)
}

fn metadata(path: &Path, manifest: &Value) -> Result<Value> {
    let desc = &manifest["config"];
    let key = desc["digest"]
        .as_str()
        .and_then(|s| s.strip_prefix("sha256:"))
        .context("config digest")?;
    let size = desc["size"].as_u64().context("config size")?;
    ensure!(size <= 65536);
    Ok(serde_json::from_slice(&blob(path, key, size)?)?)
}

fn validate(path: &Path, name: &str) -> Result<String> {
    let manifest = verified_manifest(path, name)?;
    let root = path.join("rootfs");
    let tree = profile::verify(&root, name)?;
    if let Some(policy) = oci::find(name) {
        policy.validate(&root, &metadata(path, &manifest)?)?;
    }
    Ok(tree)
}

pub fn process(
    name: &str,
    cmd: &[String],
    terminal: bool,
    options: &api::Launch,
) -> Result<oci::Process> {
    service_process(name, cmd, terminal, options, None)
}
pub fn service_process(
    name: &str,
    cmd: &[String],
    terminal: bool,
    options: &api::Launch,
    recipe: Option<&oci::Recipe>,
) -> Result<oci::Process> {
    let policy = oci::find(name).context("missing admission")?;
    if let Some(r) = recipe {
        ensure!(
            hub::current()
                && hub::epoch() == Some(r.epoch.as_str())
                && !terminal
                && options.network.is_some()
        );
        let grant = hub::policy()
            .and_then(|p| p.projects.get(&r.revision))
            .or_else(delegation::grant)
            .context("missing grant")?;
        ensure!(options.name.as_ref().and_then(|k| grant.users.get(k)) == Some(&r.uid));
    } else if terminal {
        ensure!(policy.shell() && cmd == ["sh"]);
    } else {
        ensure!(policy.permits(&cmd.iter().map(String::as_str).collect::<Vec<_>>()));
    }
    let path = location(name)?;
    let manifest = verified_manifest(&path, name)?;
    let root = path.join("rootfs");
    profile::verify(&root, name)?;
    let cfg = metadata(&path, &manifest)?;
    if let Some(site) = hub::hosted() {
        ensure!(recipe.is_some() && cmd.is_empty() && !terminal);
        site.check_image(&cfg["config"])?;
    }
    if delegation::policy().is_some() {
        ensure!(recipe.is_some() && cmd.is_empty() && !terminal);
        hub::check_delegated_image(&cfg["config"])?;
    }
    let mut process = if let Some(r) = recipe {
        let ipc = hub::policy().and_then(|p| p.ipc_image.as_ref()) == Some(&policy.manifest);
        oci::authorized(&root, cfg, cmd, r, ipc)?
    } else {
        oci::process(&root, &cfg, cmd)?
    };
    if let Some(site) = hub::hosted() {
        ensure!(
            process.script.is_none() && process.executable == "site",
            "site executable required"
        );
        site.executor_env(&mut process.env, &options.env)?;
    }
    if delegation::policy().is_some() {
        ensure!(process.script.is_none() && process.executable == "site" && process.env.is_empty());
        process.env.push("PATH=/".into());
    }
    if options != &api::Launch::default() {
        ensure!(
            hub::policy().is_some_and(|p| p.grants(options)),
            "launch options unavailable"
        );
        process.env.retain(|s| {
            !options
                .keys()
                .any(|k| s.split_once('=').is_some_and(|(name, _)| name == k))
        });
        process.env.extend(options.env.iter().cloned());
    }
    Ok(process)
}

pub fn inspect(reference: &str, engine: &engine::Engine) -> Result<Value> {
    let missing = || json!({"outcome":"rejected","reason":"image not found"});
    let resolved = resolve(reference);
    let Some(name) = resolved.as_deref() else {
        return Ok(missing());
    };
    let dir = location(name)?;
    if !dir.try_exists()? {
        return Ok(missing());
    }
    let manifest = verified_manifest(&dir, name)?;
    let binding = bound_tag(name)?;
    if is_tag(name, reference) && binding.is_none() {
        return Ok(missing());
    }
    let tree = profile::verify(&dir.join("rootfs"), name)?;
    let revision = profile::revision(name)?;
    let config = &manifest["config"];
    let key = config["digest"]
        .as_str()
        .and_then(|v| v.strip_prefix("sha256:"))
        .context("config")?;
    let metadata: Value = serde_json::from_slice(&blob(
        &dir,
        key,
        config["size"].as_u64().context("config size")?,
    )?)?;
    let diffs = metadata["rootfs"]["diff_ids"]
        .as_array()
        .context("diff IDs")?;
    let layers = manifest["layers"].as_array().context("layers")?;
    ensure!(layers.len() == diffs.len());
    let chain: Vec<_> = layers
        .iter()
        .zip(diffs)
        .map(|(d, diff)| json!({"digest":d["digest"],"compressed_bytes":d["size"],"diff_id":diff}))
        .collect();
    Ok(
        json!({"outcome":"ok","image":name,"platform":"linux/amd64","digest":revision,
        "tag":binding,"tree":tree,"config_digest":config["digest"],"layers":chain,
        "compressed_layer_bytes":layers.iter().filter_map(|l|l["size"].as_u64()).sum::<u64>(),
        "referenced":engine.references_image(&revision)?}),
    )
}

pub fn cached(name: &str) -> Result<Option<String>> {
    let path = location(name)?;
    match path.symlink_metadata() {
        Ok(_) => validate(&path, name).map(Some),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e.into()),
    }
}

// The worker has exited. Its single-use directory is below the controller's
// private parent. Never traverse a symlink or take ownership of an external inode.
fn seal(path: &Path, depth: usize, budget: &mut usize) -> Result<()> {
    ensure!(depth <= 33 && *budget > 0);
    *budget -= 1;
    let m = path.symlink_metadata()?;
    ensure!(m.uid() == UID && m.gid() == UID);
    ensure!(m.is_dir() || ((m.is_file() || m.is_symlink()) && m.nlink() == 1));
    lchown(path, Some(0), Some(0))?;
    if m.is_symlink() {
        return Ok(());
    }
    if m.is_dir() {
        for child in fs::read_dir(path)? {
            seal(&child?.path(), depth + 1, budget)?;
        }
    } else if depth == 1 {
        fs::set_permissions(path, fs::Permissions::from_mode(0o400))?;
    }
    fs::File::open(path)?.sync_all()?;
    Ok(())
}

fn commit(job: &Job, name: &str) -> Result<()> {
    let stage = &job.stage;
    let mut budget = if hub::policy().is_some() {
        16384 + 16
    } else {
        1040
    };
    seal(stage, 0, &mut budget)?;
    if hub::policy().is_some() {
        return publish_public(stage, name, job.refresh, job.expected.as_ref());
    }
    let dest = location(name)?;
    ensure!(has_index(stage, name)? == job.tagged);
    if job.refresh {
        // A warm tag pull updates its binding only after rechecking local content.
        ensure!(job.tagged && cached(name)?.is_some() && fs::read_dir(stage)?.count() == 1);
        fs::rename(stage.join("index.json"), dest.join("index.json"))?;
        fs::File::open(dest)?.sync_all()?;
        fs::remove_dir(stage)?;
        return Ok(());
    }
    validate(stage, name)?;
    ensure!(!dest.try_exists()?);
    fs::rename(stage, dest)?;
    fs::File::open(store())?.sync_all()?;
    Ok(())
}

fn publish_public(
    stage: &Path,
    source: &str,
    refresh: bool,
    expected: Option<&Approval>,
) -> Result<()> {
    private(stage)?;
    let entry = hub::read(stage)?;
    ensure!(entry.source == source);
    let a = &entry.admission;
    if let Some(Approval::Pinned(pin)) = expected {
        ensure!(
            pin.strip_prefix("sha256:") == Some(a.manifest.as_str()),
            "reviewed image digest changed"
        );
    }
    let dynamic = matches!(expected, Some(Approval::Repository));
    ensure!(dynamic == hub::dynamic());
    let manifest = content(stage, &a.manifest, a.size, true)?;
    let cfg = metadata(stage, &manifest)?;
    ensure!(cfg["os"] == "linux" && cfg["architecture"] == "amd64" && cfg["config"].is_object());
    profile::check_new_tree(&stage.join("rootfs"), &a.tree)?;
    let dest = store().join(format!("oci-{}", a.manifest));
    if dynamic {
        let key = entry.key.clone();
        if let Some(old) = hub::by_key(&key) {
            ensure!(
                hub::same_repository(source, &old.source)
                    && old.admission.size == a.size
                    && cached(&key)?.as_ref() == Some(&a.tree),
                "inconsistent revision"
            );
            fs::remove_dir_all(stage)?;
        } else {
            ensure!(!dest.try_exists()?);
            hub::register(entry)?;
            fs::rename(stage, dest)?;
            fs::File::open(store())?.sync_all()?;
        }
        return hub::bind(source, key);
    }
    if refresh {
        let existing = hub::by_source(source).context("missing local binding")?;
        ensure!(
            existing.key == entry.key && cached(&existing.key)?.as_ref() == Some(&a.tree),
            "tag drift"
        );
        fs::remove_dir_all(stage)?;
        return Ok(());
    }
    ensure!(!dest.try_exists()?);
    let registered = entry.key.clone();
    hub::register(entry)?;
    if let Err(error) = fs::rename(stage, dest) {
        if delegation::policy().is_some() {
            hub::forget_delegated(&registered)?;
        }
        return Err(error.into());
    }
    fs::File::open(store())?.sync_all()?;
    Ok(())
}

#[derive(Clone, PartialEq)]
pub enum Approval {
    Pinned(String),
    Repository,
}

struct Job {
    expected: Option<Approval>,
    id: String,
    child: Option<Child>,
    stage: PathBuf,
    failed: bool,
    tagged: bool,
    refresh: bool,
}

#[derive(Default)]
pub struct Pulls {
    jobs: BTreeMap<String, Job>,
    miss: Option<Miss>,
    last_delegated: Option<String>,
}

// One short-lived handoff per controller. No persistent reservation or
// container exists until Docker retries create with verified content.
struct Miss {
    source: String,
    peer: u32,
    approval: Approval,
    policy: String,
    until: Instant,
    ticket: Option<String>,
}

impl Miss {
    fn matches(&self, peer: u32, source: &str, policy: &str, poll: Option<&str>) -> bool {
        peer != 0
            && self.peer == peer
            && self.source == source
            && self.policy == policy
            && self.ticket.as_deref() == poll
            && Instant::now() < self.until
    }
}

impl Pulls {
    pub fn new() -> Result<Self> {
        if !store().try_exists()? {
            fs::create_dir(store())?;
            fs::File::open(BASE)?.sync_all()?;
        }
        private(&store())?;
        Ok(Self::default())
    }

    pub fn invalidate_miss(&mut self) {
        self.miss = None;
    }

    pub fn remember(&mut self, peer: u32, source: String, approval: Approval, policy: String) {
        self.miss = Some(Miss {
            source,
            peer,
            approval,
            policy,
            until: Instant::now() + Duration::from_secs(10),
            ticket: None,
        });
    }

    pub fn fetch_missing(
        &mut self,
        peer: u32,
        source: &str,
        policy: &str,
        poll: Option<&str>,
    ) -> Result<Value> {
        if !automatic()
            || !self
                .miss
                .as_ref()
                .is_some_and(|m| m.matches(peer, source, policy, poll))
        {
            return Ok(json!({"outcome":"rejected"}));
        }
        if poll.is_some() {
            let result = self.public(source, poll)?;
            if result["outcome"] != "pending" {
                self.invalidate_miss();
            }
            return Ok(result);
        }
        if self.busy() || (!hub::dynamic() && hub::by_source(source).is_some()) {
            return Ok(json!({"outcome":"conflict"}));
        }
        let mut m = self.miss.take().context("missing admission")?;
        self.jobs.clear();
        let result = self.spawn(source, false, true, None, Some(m.approval.clone()))?;
        if result["outcome"] == "pending" {
            m.ticket = Some(
                result["pull"]
                    .as_str()
                    .context("missing ticket")?
                    .to_owned(),
            );
            m.until = Instant::now() + Duration::from_secs(100);
            self.miss = Some(m);
        }
        Ok(result)
    }

    pub fn busy(&self) -> bool {
        self.jobs.values().any(|j| j.child.is_some())
    }

    pub fn tick(&mut self) {
        for (name, job) in &mut self.jobs {
            let Some(child) = job.child.as_mut() else {
                continue;
            };
            let status = match child.try_wait() {
                Ok(Some(s)) => s,
                Ok(None) => continue,
                Err(e) => {
                    eprintln!("worker wait: {e}");
                    continue;
                }
            };
            job.child = None;
            job.failed = !status.success()
                || (crate::importing() && !engine::Engine::permitted_import(name))
                || (automatic()
                    && !self.miss.as_ref().is_some_and(|m| {
                        m.matches(m.peer, name, &m.policy, Some(&job.id))
                            && job.expected.as_ref() == Some(&m.approval)
                            && engine::Engine::current_approval(name, &m.policy, &m.approval)
                    }))
                || commit(job, name)
                    .inspect_err(|err| eprintln!("image publication failed: {err:#}"))
                    .is_err();
            if !job.failed && delegation::policy().is_some() {
                self.last_delegated = Some(name.clone());
            }
            if job.failed {
                eprintln!("image preparation failed for {name}");
                let _ = fs::remove_dir_all(&job.stage);
            }
        }
    }

    pub fn remove(&mut self, reference: &str, engine: &engine::Engine) -> Result<Value> {
        if hub::dynamic() {
            return Ok(json!({"outcome":"rejected","reason":"tag retention is active"}));
        }
        let resolved = resolve(reference);
        let Some(name) = resolved.as_deref() else {
            return Ok(json!({"outcome":"rejected","reason":"unreviewed reference"}));
        };
        let digest = profile::revision(name)?;
        let binding = hub::by_key(name);
        let job_key = binding.as_ref().map_or(name, |e| e.source.as_str());
        if self
            .jobs
            .get(job_key)
            .is_some_and(|job| job.child.is_some())
            || engine.references_image(&digest)?
        {
            return Ok(
                json!({"outcome":"conflict","reason":"pull or container still references this image"}),
            );
        }
        if cached(name)?.is_none() || (is_tag(name, reference) && bound_tag(name)?.is_none()) {
            return Ok(json!({"outcome":"rejected","reason":"image not found"}));
        }
        retire(name)?;
        self.jobs.remove(job_key);
        Ok(json!({"outcome":"ok","image":name,"digest":digest,"removed":true}))
    }

    pub fn request(&mut self, reference: &str, poll: Option<&str>) -> Result<Value> {
        if let Some(policy) = hub::policy() {
            let Ok(source) = policy.canonical(reference) else {
                return Ok(
                    json!({"outcome":"rejected","reason":"invalid or denied public reference"}),
                );
            };
            return self.public(&source, poll);
        }
        let resolved = resolve(reference);
        let Some(name) = resolved.as_deref() else {
            return Ok(json!({"outcome":"rejected","reason":"unreviewed reference"}));
        };
        let digest = profile::revision(name)?;
        if ((oci::find(name).is_some() && !is_tag(name, reference))
            || matches!(name, "redis" | "nginx"))
            && (is_tag(name, reference)
                || env::var_os("SKIFFLET_OFFLINE").as_deref() != Some(std::ffi::OsStr::new("1")))
        {
            return Ok(
                json!({"outcome":"rejected","reason":"this profile requires offline pinned imports"}),
            );
        }
        let tagged = is_tag(name, reference);
        if poll.is_some() && !self.jobs.contains_key(name) {
            return Ok(json!({"outcome":"unknown","reason":"pull session lost, inspect images"}));
        }
        if let Some(job) = self.jobs.get(name) {
            if poll.is_some_and(|id| id != job.id || tagged != job.tagged) {
                return Ok(json!({"outcome":"unknown","reason":"pull replaced"}));
            }
            if job.child.is_some() && tagged != job.tagged {
                return Ok(
                    json!({"outcome":"conflict","reason":"different pull policy in progress"}),
                );
            }
            if job.child.is_some() {
                return Ok(json!({"outcome":"pending","pull":job.id,"image":name,"digest":digest}));
            }
            if poll.is_some() && job.failed {
                return Ok(json!({"outcome":"unavailable","reason":"image preparation failed"}));
            }
        }
        let present = cached(name)?.is_some();
        if present && (!tagged || poll.is_some()) {
            let hit = poll.is_none() || self.jobs.get(name).is_some_and(|j| j.refresh);
            let binding = bound_tag(name)?;
            ensure!(!tagged || binding.is_some());
            return Ok(
                json!({"outcome":"ok","image":name,"digest":digest,"tag":binding,"cached":hit}),
            );
        }
        if poll.is_some() {
            return Ok(json!({"outcome":"unknown","reason":"pull interrupted"}));
        }
        self.spawn(name, present, tagged, Some(digest), None)
    }
    // Serialized with Compose and publication in the controller loop.
    pub fn delegated_pull(
        &mut self,
        engine: &engine::Engine,
        d: &delegation::File,
        source: &str,
    ) -> Result<Value> {
        ensure!(d.image(source) && hub::current());
        if self.busy() {
            return Ok(json!({"outcome":"conflict","reason":"image worker busy"}));
        }
        let (_, digest) = source.split_once('@').context("missing digest")?;
        if hub::by_key(&format!("oci@{digest}")).is_some_and(|entry| entry.source != source) {
            return Ok(json!({"outcome":"rejected","reason":"manifest belongs to another source"}));
        }
        if hub::by_source(source).is_none() && hub::inventory_len() >= d.image_limit() {
            let mut stmt = engine.db.prepare(
                "SELECT m.image FROM oci_projects p JOIN oci_members m USING(generation)
                 WHERE p.phase='down' ORDER BY p.rowid DESC LIMIT ?1",
            )?;
            let rollback = stmt
                .query_map([d.max_workloads], |row| row.get::<_, String>(0))?
                .collect::<rusqlite::Result<Vec<_>>>()?;
            let mut candidate = None;
            for item in hub::entries() {
                ensure!(d.image(&item.source));
                if self.last_delegated.as_ref() == Some(&item.source)
                    || rollback.contains(&item.source)
                    || engine.references_image(&profile::revision(&item.key)?)?
                {
                    continue;
                }
                candidate = Some(item);
                break;
            }
            let Some(item) = candidate else {
                return Ok(
                    json!({"outcome":"unavailable","reason":"no reclaimable delegated image"}),
                );
            };
            ensure!(cached(&item.key)?.as_ref() == Some(&item.admission.tree) && hub::current());
            retire(&item.key)?;
            hub::forget_delegated(&item.key)?;
        }
        let reply = self.request(source, None)?;
        if reply["outcome"] == "ok" {
            self.last_delegated = Some(source.to_owned());
        }
        Ok(reply)
    }

    fn public(&mut self, source: &str, poll: Option<&str>) -> Result<Value> {
        if let Some(id) = poll {
            let Some(job) = self.jobs.get(source).filter(|j| j.id == id) else {
                return Ok(json!({"outcome":"unknown","reason":"pull session lost"}));
            };
            if job.child.is_some() {
                return Ok(json!({"outcome":"pending","pull":id}));
            }
            if job.failed {
                return Ok(
                    json!({"outcome":"unavailable","reason":"registry, descriptor or publication failure"}),
                );
            }
            let e = hub::by_source(source).context("missing publication")?;
            ensure!(cached(&e.key)?.is_some());
            return Ok(
                json!({"outcome":"ok","image":e.key,"digest":profile::revision(&e.key)?,"tag":source,"cached":job.refresh}),
            );
        }
        if env::var_os("SKIFFLET_OFFLINE").is_some()
            && !(lan::offline()
                && source.contains("@sha256:")
                && hub::policy()
                    .is_some_and(|p| delegation::policy().is_some() || !p.projects.is_empty()))
        {
            return Ok(json!({"outcome":"unavailable","reason":"offline controller"}));
        }
        if self.busy() {
            return Ok(json!({"outcome":"conflict","reason":"image worker busy"}));
        }
        // A delegated reference pins the platform manifest. An agent replay
        // must not turn a committed pull into another registry operation.
        if delegation::policy().is_some() {
            if let Some(e) = hub::by_source(source) {
                ensure!(cached(&e.key)?.is_some());
                let digest = profile::revision(&e.key)?;
                ensure!(source.split_once('@').is_some_and(|(_, pin)| pin == digest));
                return Ok(
                    json!({"outcome":"ok","image":e.key,"digest":digest,"tag":source,"cached":true}),
                );
            }
        }
        let present = match hub::by_source(source) {
            Some(e) => cached(&e.key)?.is_some(),
            None => false,
        };
        // Keep the previous poll result only until the next public pull.
        self.jobs.clear();
        self.spawn(source, present, true, None, None)
    }
    fn spawn(
        &mut self,
        name: &str,
        present: bool,
        tagged: bool,
        digest: Option<String>,
        expected: Option<Approval>,
    ) -> Result<Value> {
        ensure!(expected.is_some() == automatic());
        // Keep worker memory inside the fixed controller budget.
        if self.jobs.values().any(|job| job.child.is_some()) {
            return Ok(json!({"outcome":"conflict","reason":"image worker busy"}));
        }
        // Only the reviewed alias and a fixed mode reach the worker.
        ensure!(
            engine::fs2_available()?
                > (1 << 30)
                    + if hub::policy().is_some() {
                        640 << 20
                    } else {
                        64 << 20
                    },
            "low disk space"
        );
        let id = fs::read_to_string("/proc/sys/kernel/random/uuid")?
            .trim()
            .replace('-', "");
        let credential = registry_auth::credential(name)?;
        let stage = store().join(format!(".pull-{id}"));
        fs::create_dir(&stage)?;
        lchown(&stage, Some(UID), Some(UID))?;
        let mut cmd = Command::new("/usr/bin/timeout");
        cmd.current_dir(&stage)
            .env_clear()
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .args([
                "-k",
                "2",
                "90",
                "/usr/bin/setpriv",
                "--reuid=65531",
                "--regid=65531",
                "--clear-groups",
                "--no-new-privs",
                "/usr/bin/python3",
                "-IB",
                WORKER,
                "--worker",
                name,
                "--mode",
                if hub::policy().is_some() {
                    "public"
                } else if present {
                    "refresh"
                } else if tagged {
                    "tag"
                } else {
                    "pin"
                },
            ]);
        match &expected {
            Some(Approval::Pinned(pin)) => {
                cmd.env("SKIFFLET_EXPECTED_MANIFEST", pin);
            }
            Some(Approval::Repository) => ensure!(hub::dynamic()),
            None if delegation::policy().is_some() => {
                cmd.env("SKIFFLET_CLOUD_WORKER", "1");
                if let Some(file) = credential {
                    cmd.env("SKIFFLET_REGISTRY_AUTH", "bearer")
                        .stdin(Stdio::from(file));
                }
            }
            None if lan::offline() => {
                cmd.args(["--offline", OFFLINE]);
            }
            None => {}
        }
        if env::var_os("SKIFFLET_JOB_IMAGE").is_some() {
            cmd.env("SKIFFLET_READONLY_ALIASES", "1");
        }
        let child = cmd.spawn().inspect_err(|_| {
            let _ = fs::remove_dir(&stage);
        })?;
        self.jobs.insert(
            name.to_owned(),
            Job {
                expected,
                id: id.clone(),
                child: Some(child),
                stage,
                failed: false,
                tagged,
                refresh: present,
            },
        );
        Ok(json!({"outcome":"pending","pull":id,"image":name,"digest":digest}))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn select_one_reviewed_platform() {
        let desc = json!({"platform":{"os":"linux","architecture":"amd64"},"size":1022,
            "mediaType":"application/vnd.oci.image.manifest.v1+json","digest":profile::revision("alpine").unwrap()});
        let mut index = json!({"schemaVersion":2,"mediaType":"application/vnd.oci.image.index.v1+json","manifests":[desc]});
        assert!(check_index(&index, "alpine").is_ok());
        for field in ["digest", "size", "mediaType", "platform"] {
            let mut bad = index.clone();
            bad["manifests"][0][field] = Value::Null;
            assert!(check_index(&bad, "alpine").is_err());
        }
        index["manifests"] = json!([desc, desc]);
        assert!(check_index(&index, "alpine").is_err());
    }

    #[test]
    fn reviewed_references_only() {
        assert_eq!(resolve("alpine:3.23").as_deref(), Some("alpine"));
        assert_eq!(resolve("bash:5.3").as_deref(), Some("bash"));
        assert_eq!(resolve("alpine").as_deref(), Some("alpine"));
        let pin = profile::revision("alpine").unwrap();
        assert_eq!(resolve(&format!("alpine@{pin}")).as_deref(), Some("alpine"));
        for name in [
            "../alpine",
            "alpine:latest",
            "alpine-id",
            "example.org/alpine",
            "alpine@sha256:123",
            &format!("hello-world@{pin}"),
        ] {
            assert!(resolve(name).is_none());
        }
    }

    #[test]
    fn miss_is_bound_to_process_source_and_policy() {
        let mut pulls = Pulls::default();
        pulls.remember(
            42,
            "library/alpine:3.22".into(),
            Approval::Pinned("pin".into()),
            "grant".into(),
        );
        let m = pulls.miss.as_mut().unwrap();
        let source = "library/alpine:3.22";
        assert!(m.matches(42, source, "grant", None));
        assert!(!m.matches(50, source, "grant", None));
        assert!(!m.matches(42, "library/alpine:latest", "grant", None));
        assert!(!m.matches(42, source, "changed", None));
        assert!(!m.matches(42, source, "grant", Some("forged")));
        m.ticket = Some("ticket".into());
        assert!(!m.matches(42, source, "grant", None));
        assert!(m.matches(42, source, "grant", Some("ticket")));
        m.until = Instant::now();
        assert!(!m.matches(42, source, "grant", Some("ticket")));
        pulls.invalidate_miss();
        assert!(pulls.miss.is_none());
    }
}
