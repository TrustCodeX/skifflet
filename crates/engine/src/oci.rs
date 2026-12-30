//! Operator authorization is deployment data. A request never supplies a path.
use super::*;
use serde::{Deserialize, Serialize};
use std::{collections::BTreeMap, sync::OnceLock};

const POLICY: &str = "/opt/skifflet-v0220/oci.json";
type Admissions = BTreeMap<String, Admission>;
static IMAGES: OnceLock<Admissions> = OnceLock::new();

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Admission {
    pub manifest: String,
    pub size: u64,
    pub tree: String,
    commands: Vec<Vec<String>>,
    #[serde(default)]
    shell: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub hub: Option<Hub>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Hub {
    repository: String,
    tag: String,
}
impl Hub {
    pub fn reference(&self) -> String {
        format!("{}:{}", self.repository, self.tag)
    }
    fn validate(&self) -> Result<()> {
        let valid = |s: &str| {
            (1..=64).contains(&s.len())
                && s.bytes()
                    .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
                && !s.starts_with('-')
                && !s.ends_with('-')
                && !s.contains("--")
        };
        ensure!(
            valid(&self.repository)
                && (1..=128).contains(&self.tag.len())
                && self.tag.split('.').all(valid),
            "unsupported Hub name"
        );
        ensure!(
            !profile::NAMES.contains(&self.repository.as_str())
                || profile::pin(&self.repository, "tag")? != self.tag,
            "reserved tag"
        );
        Ok(())
    }
}

pub fn hex(s: &str) -> bool {
    s.len() == 64
        && s.bytes()
            .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
}
pub fn literal(s: &str) -> bool {
    s.len() <= 256 && !s.chars().any(char::is_control)
}
fn policy(bytes: &[u8]) -> Result<Admissions> {
    let items: Admissions = serde_json::from_slice(bytes)?;
    ensure!(items.len() <= 8, "image limit");
    let mut tags = std::collections::BTreeSet::new();
    for (name, a) in &items {
        if let Some(h) = &a.hub {
            h.validate()?;
            ensure!(tags.insert(h.reference()), "ambiguous tag");
        }
        ensure!(hex(&a.manifest) && hex(&a.tree) && name == &format!("oci@sha256:{}", a.manifest));
        ensure!((1..=65536).contains(&a.size) && (1..=16).contains(&a.commands.len()));
        for cmd in &a.commands {
            ensure!(
                cmd.len() <= 32
                    && cmd.iter().all(|arg| literal(arg))
                    && cmd
                        .first()
                        .is_none_or(|x| !x.is_empty() && !x.starts_with("--"))
                    && serde_json::to_vec(cmd)?.len() <= 1024
            );
        }
    }
    Ok(items)
}

pub fn load() -> Result<()> {
    let path = Path::new(POLICY);
    let dir = path.parent().unwrap().symlink_metadata()?;
    ensure!(dir.is_dir() && dir.uid() == 0 && dir.mode() & 0o022 == 0);
    let entries = match path.symlink_metadata() {
        Ok(m) => {
            ensure!(
                m.is_file()
                    && m.uid() == 0
                    && m.gid() == 0
                    && m.nlink() == 1
                    && m.mode() & 0o7777 == 0o444
                    && m.len() <= 65536,
                "invalid admission file"
            );
            policy(&fs::read(path)?)?
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Admissions::new(),
        Err(e) => return Err(e.into()),
    };
    ensure!(
        hub::policy().is_none() || entries.is_empty(),
        "mixed image policies"
    );
    ensure!(IMAGES.set(entries).is_ok());
    hub::restore()?;
    Ok(())
}
pub fn identity() -> Result<String> {
    Ok(digest(serde_json::to_vec(&(IMAGES.get(), hub::policy()))?))
}
pub fn names() -> impl Iterator<Item = &'static str> {
    IMAGES
        .get()
        .into_iter()
        .flat_map(|p| p.keys().map(String::as_str))
        .chain(hub::entries().map(|e| e.key.as_str()))
}
pub fn find(name: &str) -> Option<&'static Admission> {
    IMAGES
        .get()?
        .get(name)
        .or_else(|| hub::by_key(name).map(|e| &e.admission))
}
pub fn tagged(value: &str) -> Option<&'static str> {
    if hub::policy().is_some() {
        return hub::by_source(value).map(|e| e.key.as_str());
    }
    let value = value.strip_prefix("docker.io/library/").unwrap_or(value);
    IMAGES
        .get()?
        .iter()
        .find_map(|(k, a)| (a.hub.as_ref()?.reference() == value).then_some(k.as_str()))
}
pub fn reference(value: &str) -> Option<&'static str> {
    if let Some(e) = hub::by_key(value) {
        return Some(&e.key);
    }
    IMAGES
        .get()?
        .get_key_value(value)
        .map(|(key, _)| key.as_str())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn scoped_names_only() {
        let h = |repository: &str, tag: &str| {
            Hub {
                repository: repository.into(),
                tag: tag.into(),
            }
            .validate()
        };
        assert!(h("alpine", "latest").is_ok());
        assert!(h("busybox", "1.37.0-musl").is_ok());
        for (repo, tag) in [
            ("alpine", "3.23"),
            ("user/repo", "latest"),
            ("abc", ".."),
            ("abc", "bad?"),
            ("..", "tag"),
            ("a", "x/y"),
        ] {
            assert!(h(repo, tag).is_err());
        }
    }
    #[test]
    fn admission_is_data_only() {
        let key = format!("oci@sha256:{}", "a".repeat(64));
        let mut p = json!({(key.clone()):{"manifest":"a".repeat(64),"size":600,"tree":"b".repeat(64),"commands":[[],["id","-u"]]}});
        assert!(policy(&serde_json::to_vec(&p).unwrap()).is_ok());
        for (field, value) in [
            ("size", json!(0)),
            ("manifest", json!("c".repeat(64))),
            ("tree", json!("../outside")),
            ("commands", json!([["--volume"]])),
            ("path", json!("/tmp")),
        ] {
            let old = p.clone();
            p[&key][field] = value;
            assert!(policy(&serde_json::to_vec(&p).unwrap()).is_err());
            p = old;
        }
    }
}

/// Exact, durable input to the workload. The host observes the resolved
/// inode, while argv[0] retains the applet name chosen by the image.
#[derive(Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Process {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub recipe: Option<Recipe>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub image_probe: Option<api::Probe>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub scratch_volume: Option<String>,
    pub args: Vec<String>,
    pub env: Vec<String>,
    pub cwd: String,
    pub executable: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub script: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub handoff: Option<String>,
    pub replacement: Vec<String>,
}

impl Admission {
    pub fn public(manifest: String, size: u64, tree: String) -> Self {
        Self {
            manifest,
            size,
            tree,
            hub: None,
            commands: vec![],
            shell: false,
        }
    }
    pub fn shell(&self) -> bool {
        hub::policy().map_or(self.shell, |p| p.allow_terminal)
    }
    pub fn permits(&self, args: &[&str]) -> bool {
        if let Some(p) = hub::policy() {
            return p.permits(args);
        }
        self.commands.iter().any(|cmd| cmd == args)
    }
    pub fn validate(&self, root: &Path, metadata: &Value) -> Result<()> {
        if self.shell {
            process(root, metadata, &["sh".to_owned()])?;
        }
        for cmd in &self.commands {
            process(root, metadata, cmd)?;
        }
        Ok(())
    }
}

fn absolute(s: &str) -> bool {
    s == "/"
        || (literal(s)
            && s.starts_with('/')
            && s[1..]
                .split('/')
                .all(|part| !matches!(part, "" | "." | "..")))
}

fn image_path(parts: &[String]) -> bool {
    !matches!(
        parts.first().map(String::as_str),
        Some("dev" | "proc" | "tmp" | "sys")
    )
}

// Resolve a component at a time from a verified, immutable tree. Never
// pass a link target to host path resolution or traverse a mounted path.
fn lookup(root: &Path, path: &str, dir: bool) -> Result<Option<String>> {
    ensure!(absolute(path), "absolute image path required");
    let mut todo = path
        .split('/')
        .filter(|x| !x.is_empty())
        .map(String::from)
        .rev()
        .collect::<Vec<_>>();
    let mut parts: Vec<String> = vec![];
    let mut links = 0;
    while let Some(part) = todo.pop() {
        match part.as_str() {
            "." => continue,
            ".." => {
                ensure!(parts.pop().is_some(), "escaping link");
                continue;
            }
            _ => parts.push(part),
        }
        ensure!(
            image_path(&parts) && parts.len() <= 32,
            "hidden or deep path"
        );
        let current = root.join(parts.join("/"));
        let m = match current.symlink_metadata() {
            Ok(m) => m,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
            Err(e) => return Err(e.into()),
        };
        if m.is_symlink() {
            links += 1;
            let target = fs::read_link(&current)?;
            let target = target.to_str().context("non-UTF8 link")?;
            ensure!(
                links <= 24 && !target.starts_with('/') && literal(target),
                "invalid link chain"
            );
            parts.pop();
            todo.extend(
                target
                    .split('/')
                    .filter(|x| !x.is_empty())
                    .rev()
                    .map(String::from),
            );
        } else if !todo.is_empty() || dir {
            ensure!(m.is_dir() && m.mode() & 1 != 0, "inaccessible directory");
        } else {
            ensure!(m.is_file() && m.mode() & 1 != 0, "non-executable program");
            return Ok(Some(parts.join("/")));
        }
    }
    ensure!(dir, "expected program");
    Ok(Some(parts.join("/")))
}

fn strings(v: &Value) -> Result<Vec<String>> {
    if v.is_null() {
        return Ok(vec![]);
    }
    let items = v.as_array().context("expected literal list")?;
    ensure!(items.len() <= 32);
    items
        .iter()
        .map(|v| {
            let s = v.as_str().context("expected string")?;
            ensure!(literal(s));
            Ok(s.to_owned())
        })
        .collect()
}

// An explicit shell override is available only to a digest authorized
// for the private IPC profile. Never run image entrypoint setup as root.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Recipe {
    /// Stable for retries and manual starts of one container generation.
    pub container: String,
    pub created: u64,
    pub links: api::Links,
    pub revision: String,
    pub epoch: String,
    pub uid: u32,
    pub user: Option<String>,
    pub entrypoint: Option<Vec<String>>,
    pub clear_command: bool,
    pub inherit_probe: bool,
}
fn image_user(root: &Path, user: &str) -> Result<u32> {
    ensure!(api::account(user), "invalid account");
    let (name, group) = user
        .split_once(':')
        .map_or((user, None), |(u, g)| (u, Some(g)));
    let lookup_id = |file: &str, name: &str| -> Result<(u32, String)> {
        ensure!(root.join("etc").symlink_metadata()?.is_dir());
        let path = root.join("etc").join(file);
        let m = path.symlink_metadata()?;
        ensure!(m.is_file() && m.len() <= 65536);
        let text = fs::read_to_string(path)?;
        let mut rows = text
            .lines()
            .map(|l| l.split(':').collect::<Vec<_>>())
            .filter(|r| r.first() == Some(&name));
        let row = rows.next().context("unknown image account")?;
        ensure!(
            rows.next().is_none() && row.len() >= 4,
            "ambiguous image account"
        );
        Ok((row[2].parse()?, row[3].into()))
    };
    let (uid, primary) = if let Ok(uid) = name.parse::<u32>() {
        (uid, uid.to_string())
    } else {
        lookup_id("passwd", name)?
    };
    let gid: u32 = match group {
        Some(s) => match s.parse() {
            Ok(id) => id,
            Err(_) => lookup_id("group", s)?.0,
        },
        None => primary.parse()?,
    };
    ensure!(
        (1..=65532).contains(&uid) && uid == gid,
        "require approved matching uid and gid"
    );
    Ok(uid)
}
fn image_probe(raw: Value) -> Result<Option<api::Probe>> {
    if raw["Test"] == json!(["NONE"]) {
        return Ok(None);
    }
    let mut normalized = json!({"test":raw["Test"]});
    for (key, out) in [
        ("Interval", "interval"),
        ("Timeout", "timeout"),
        ("StartPeriod", "start_period"),
    ] {
        if let Some(v) = raw.get(key) {
            let ns = v.as_u64().context("invalid image health time")?;
            ensure!(ns % 1_000_000_000 == 0);
            normalized[out] = format!("{}s", ns / 1_000_000_000).into();
        }
    }
    if let Some(v) = raw.get("Retries") {
        normalized["retries"] = v.clone();
    }
    ensure!(raw.as_object().is_some_and(|m| m.keys().all(|k| matches!(
        k.as_str(),
        "Test" | "Interval" | "Timeout" | "StartPeriod" | "Retries"
    ))));
    api::Probe::parse(&normalized)
}
pub fn authorized(
    root: &Path,
    mut metadata: Value,
    cmd: &[String],
    recipe: &Recipe,
    ipc: bool,
) -> Result<Process> {
    let cfg = &mut metadata["config"];
    let user = recipe
        .user
        .as_deref()
        .or_else(|| cfg["User"].as_str())
        .context("explicit non-root identity required")?;
    ensure!(
        image_user(root, user)? == recipe.uid,
        "service identity mismatch"
    );
    cfg["User"] = Value::Null;
    if let Some(args) = &recipe.entrypoint {
        cfg["Entrypoint"] = json!(args);
    }
    if recipe.clear_command || recipe.entrypoint.is_some() {
        cfg["Cmd"] = Value::Null;
    }
    let check = cfg["Healthcheck"].take();
    let probe = if recipe.inherit_probe && !check.is_null() {
        image_probe(check)?
    } else {
        None
    };
    let mut p = if ipc {
        overridden(root, metadata, cmd)?
    } else {
        process(root, &metadata, cmd)?
    };
    p.recipe = Some(recipe.clone());
    p.image_probe = probe;
    Ok(p)
}
fn overridden(root: &Path, mut metadata: Value, cmd: &[String]) -> Result<Process> {
    let cfg = &mut metadata["config"];
    ensure!(
        cfg["StopSignal"] == "SIGINT",
        "expected reviewed interrupt policy"
    );
    let volumes = cfg["Volumes"]
        .as_object()
        .context("expected image volume")?;
    ensure!(volumes.len() == 1);
    let (target, options) = volumes.iter().next().unwrap();
    ensure!(
        target.starts_with("/var/lib/")
            && options == &json!({})
            && lookup(root, target, true)?.as_deref() == Some(&target[1..])
    );
    let mut path = root.to_owned();
    for component in target[1..].split('/') {
        path.push(component);
        ensure!(path.symlink_metadata()?.is_dir());
    }
    ensure!(
        fs::read_dir(path)?.next().is_none(),
        "nonempty image volume"
    );
    let target = target.clone();
    cfg["Volumes"] = Value::Null;
    cfg["StopSignal"] = Value::Null;

    // Permit horizontal whitespace in this pinned image's build flags.
    let env = cfg["Env"].as_array_mut().context("missing environment")?;
    let original = env
        .iter()
        .map(|v| {
            v.as_str()
                .map(String::from)
                .context("invalid image environment")
        })
        .collect::<Result<Vec<_>>>()?;
    for (v, s) in env.iter_mut().zip(&original) {
        *v = json!(s.replace('\t', " "));
    }
    let mut process = derive(root, &metadata, cmd, false)?;
    process.env = original;
    process.scratch_volume = Some(target);
    Ok(process)
}
pub fn process(root: &Path, metadata: &Value, cmd: &[String]) -> Result<Process> {
    derive(root, metadata, cmd, hub::policy().is_some())
}
fn derive(root: &Path, metadata: &Value, cmd: &[String], scripts: bool) -> Result<Process> {
    ensure!(metadata["os"] == "linux" && metadata["architecture"] == "amd64");
    let config = &metadata["config"];
    ensure!(config.is_object());
    for field in ["Volumes", "Healthcheck", "OnBuild", "Shell"] {
        ensure!(config[field].is_null(), "unsupported image behavior");
    }
    ensure!(config["StopSignal"].is_null() || config["StopSignal"] == "SIGTERM");
    ensure!(
        config["User"].is_null()
            || matches!(config["User"].as_str(), Some("" | "65532" | "65532:65532")),
        "unsupported image user"
    );
    let cwd = match &config["WorkingDir"] {
        Value::Null => "/",
        Value::String(s) if s.is_empty() => "/",
        v => v.as_str().context("invalid working directory")?,
    };
    ensure!(
        lookup(root, cwd, true)?.is_some(),
        "missing working directory"
    );
    let env = strings(&config["Env"])?;
    let mut entries = BTreeMap::new();
    for pair in &env {
        let (k, v) = pair.split_once('=').context("invalid environment")?;
        ensure!(
            !k.is_empty()
                && k.bytes().enumerate().all(|(i, b)| b == b'_'
                    || b.is_ascii_alphabetic()
                    || (i > 0 && b.is_ascii_digit()))
                && entries.insert(k, v).is_none(),
            "ambiguous environment"
        );
    }
    let mut args = strings(&config["Entrypoint"])?;
    let defaults = strings(&config["Cmd"])?;
    let default_program = defaults.first().cloned();
    args.extend(if cmd.is_empty() {
        defaults
    } else {
        cmd.to_vec()
    });
    ensure!(
        !args.is_empty() && args.len() <= 32 && !args[0].is_empty(),
        "missing process"
    );
    let resolve = |program: &str| -> Result<Option<(String, String)>> {
        let candidates = if program.contains('/') {
            vec![program.to_owned()]
        } else {
            entries
                .get("PATH")
                .context("missing image PATH")?
                .split(':')
                .map(|dir| {
                    ensure!(absolute(dir), "unsafe PATH");
                    Ok(format!("{}/{}", dir.trim_end_matches('/'), program))
                })
                .collect::<Result<Vec<_>>>()?
        };
        for path in candidates {
            if let Some(exe) = lookup(root, &path, false)? {
                return Ok(Some((path, exe)));
            }
        }
        Ok(None)
    };
    let (path, target) = resolve(&args[0])?.context("no executable in image")?;
    args[0] = path;
    let mut executable = target.clone();
    let mut script = None;
    let mut handoff = None;
    if let Some(interpreter) = header(root, &target)? {
        ensure!(
            scripts
                && !config["Entrypoint"].is_null()
                && !strings(&config["Entrypoint"])?.is_empty(),
            "script entrypoint required"
        );
        executable = lookup(root, &interpreter, false)?.context("missing interpreter")?;
        ensure!(header(root, &executable)?.is_none(), "nested interpreter");
        script = Some(target);
        // A wrapper can exec the literal command or prepend the default
        // command to options. Track only a verified in-image ELF candidate.
        if let Some(program) = args.get(1) {
            let candidate = if program.starts_with('-') {
                default_program.as_ref()
            } else {
                Some(program)
            };
            if let Some(program) = candidate.filter(|p| !p.is_empty() && !p.starts_with('-')) {
                if let Some((_, next)) = resolve(program)? {
                    ensure!(header(root, &next)?.is_none(), "script handoff");
                    handoff = Some(next);
                }
            }
        }
    }
    Ok(Process {
        scratch_volume: None,
        recipe: None,
        image_probe: None,
        args,
        env,
        cwd: cwd.into(),
        executable,
        script,
        handoff,
        replacement: cmd.to_vec(),
    })
}

// Only inspect a component-resolved path in the sealed image, never a
// shebang pathname on the host. Linux performs the exec inside the root.
fn header(root: &Path, program: &str) -> Result<Option<String>> {
    use std::io::Read;
    let mut data = Vec::new();
    fs::File::open(root.join(program))?
        .take(256)
        .read_to_end(&mut data)?;
    if data.starts_with(b"#!") {
        let end = data
            .iter()
            .position(|&c| c == b'\n')
            .context("unterminated shebang")?;
        let value = std::str::from_utf8(&data[2..end])?;
        ensure!(
            absolute(value) && value.bytes().all(|b| b.is_ascii_graphic()),
            "expected absolute interpreter without arguments"
        );
        return Ok(Some(value.into()));
    }
    ensure!(
        data.len() >= 20 && &data[..6] == b"\x7fELF\x02\x01" && data[18..20] == [62, 0],
        "expected amd64 ELF"
    );
    Ok(None)
}

#[cfg(test)]
mod process_tests {
    use super::*;
    use std::os::unix::fs::{symlink, PermissionsExt};

    #[test]
    fn process_is_derived_from_image_only() -> Result<()> {
        let root = env::temp_dir().join(format!("skifflet-oci-test-{}", std::process::id()));
        fs::create_dir(&root)?;
        let bin = root.join("bin");
        fs::create_dir(&bin)?;
        fs::set_permissions(&bin, fs::Permissions::from_mode(0o755))?;
        let mut header = [0u8; 20];
        header[..6].copy_from_slice(b"\x7fELF\x02\x01");
        header[18] = 62;
        fs::write(bin.join("program"), header)?;
        fs::set_permissions(bin.join("program"), fs::Permissions::from_mode(0o555))?;
        symlink("program", bin.join("alias"))?;
        symlink("../../outside", bin.join("escape"))?;
        symlink("loop", bin.join("loop"))?;
        let m = json!({"os":"linux","architecture":"amd64","config":{"Entrypoint":["alias","first"],"Cmd":["second"],"WorkingDir":"/bin","Env":["PATH=/bin","TASK=a=b"]}});
        let p = process(&root, &m, &[])?;
        assert_eq!(p.executable, "bin/program");
        assert_eq!(p.args, ["/bin/alias", "first", "second"]);
        assert_eq!(p.cwd, "/bin");
        assert_eq!(p.env, ["PATH=/bin", "TASK=a=b"]);
        assert_eq!(
            process(&root, &m, &["two words".into()])?.args,
            ["/bin/alias", "first", "two words"]
        );
        for (field, value) in [
            ("User", json!("0")),
            ("WorkingDir", json!("/tmp")),
            ("WorkingDir", json!("/bin/..")),
            ("Env", json!(["PATH=/bin", "PATH=/sbin"])),
            ("Env", json!([])),
            ("Env", json!(["PATH=.:/bin"])),
            ("Entrypoint", json!(["escape"])),
            ("Entrypoint", json!(["loop"])),
            ("Entrypoint", json!(["./program"])),
            ("Cmd", json!("shell form")),
            ("Cmd", json!(["\u{0}"])),
            ("Healthcheck", json!({"Test":["CMD","false"]})),
        ] {
            let mut bad = m.clone();
            bad["config"][field] = value;
            assert!(process(&root, &bad, &[]).is_err(), "{field}");
        }
        let wrapper = bin.join("entry");
        let config = json!({"os":"linux","architecture":"amd64","config":{"Entrypoint":["entry"],"Cmd":["program"],"Env":["PATH=/bin"]}});
        fs::write(&wrapper, b"#!/bin/alias\nexec \"$@\"\n")?;
        fs::set_permissions(&wrapper, fs::Permissions::from_mode(0o755))?;
        let script = derive(&root, &config, &[], true)?;
        assert_eq!(script.args, ["/bin/entry", "program"]);
        assert_eq!(script.script.as_deref(), Some("bin/entry"));
        assert_eq!(script.executable, "bin/program");
        assert_eq!(script.handoff.as_deref(), Some("bin/program"));
        assert!(derive(&root, &config, &[], false).is_err());
        for bad in [
            "#!relative\n",
            "#!/bin/entry\n",
            "#!/bin/escape\n",
            "#!/bin/program -c\n",
            "#!/bin/program",
            "#!/bin/missing\n",
            "#!/tmp/program\n",
        ] {
            fs::write(&wrapper, bad)?;
            assert!(derive(&root, &config, &[], true).is_err(), "{bad}");
        }
        fs::remove_dir_all(root)?;
        Ok(())
    }
}
