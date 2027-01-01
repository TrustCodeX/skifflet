//! Reviewed Linux/amd64 admission. No request can supply paths, argv or OCI JSON.
use super::*;
use engine::Intent;
use std::os::unix::fs::{symlink, PermissionsExt};
pub use storage::{attachment, Attachment};

const PINS: &str = include_str!("../images.json");
const INIT: &str = "/opt/skifflet-v0380/skifflet-init";
const NET: &str = "/opt/skifflet-v0380/skifflet-net";
fn extension(mode: &str) -> bool {
    mode == "alpine-sleep" || network::enabled(mode)
}
fn extra_path(mode: &str) -> &'static Path {
    Path::new(if network::enabled(mode) { NET } else { INIT })
}
pub(crate) fn init_digest(path: &Path) -> Result<String> {
    let m = immutable(path)?;
    ensure!(
        m.is_file() && m.mode() & 0o777 == 0o555 && m.len() < 2 << 20,
        "unexpected init"
    );
    Ok(digest(fs::read(path)?))
}
fn binding(name: &str, tree: String, path: &Path) -> Result<String> {
    if !extension(name) {
        return Ok(tree);
    }
    Ok(digest(format!("{tree}:{}", init_digest(path)?)))
}
pub const NAMES: [&str; 5] = ["hello-world", "alpine", "bash", "nginx", "redis"];

pub fn resolve<'a>(name: &'a str, command: &[&str]) -> Option<&'a str> {
    if let Some(key) = oci::reference(name) {
        return oci::find(key)?.permits(command).then_some(key);
    }
    match (name, command) {
        ("hello-world", []) => Some("hello-world"),
        ("bash", []) => Some("bash"),
        ("alpine", []) => Some("alpine"),
        ("alpine", ["id", "-u"]) => Some("alpine-id"),
        ("alpine", ["sleep", "8"]) => Some("alpine-sleep"),
        ("alpine", cmd) => storage::mode(cmd).or_else(|| network::mode(cmd)),
        _ => None,
    }
}
pub fn image(mode: &str) -> Result<&str> {
    if let Some(name) = oci::reference(mode) {
        return Ok(name);
    }
    match mode {
        "bash" => Ok("bash"),
        "nginx" => Ok("nginx"),
        "redis" => Ok("redis"),
        "hello-world" => Ok("hello-world"),
        "alpine" | "alpine-id" | "alpine-sleep" | "alpine-storage" => Ok("alpine"),
        n if network::enabled(n) => Ok("alpine"),
        _ => anyhow::bail!("unreviewed profile"),
    }
}
pub fn pin(name: &str, field: &str) -> Result<String> {
    if let Some(a) = oci::find(name) {
        return match field {
            "tree" => Ok(a.tree.clone()),
            "manifest" => Ok(a.manifest.clone()),
            _ => anyhow::bail!("digest-only image"),
        };
    }
    let pins: Value = serde_json::from_str(PINS)?;
    Ok(pins[name][field]
        .as_str()
        .ok_or(anyhow::anyhow!("unreviewed image"))?
        .to_owned())
}
pub fn revision(name: &str) -> Result<String> {
    // A collected invocation keeps its immutable revision after image retirement.
    if let Some(hash) = name.strip_prefix("oci@sha256:").filter(|s| oci::hex(s)) {
        return Ok(format!("sha256:{hash}"));
    }
    Ok(format!("sha256:{}", pin(image(name)?, "manifest")?))
}
pub const TRIAL_FAULTS: bool = false;

pub fn capacity() -> usize {
    2
}
pub fn log_line(line: &str) -> bool {
    !line.is_empty() && line.len() <= 512 && !line.chars().any(char::is_control)
}

pub fn deployment() -> Result<String> {
    let mut deployment = json!({
        "identity":fs::read_to_string(Path::new(BASE).join("identity"))?,
        "init":init_digest(Path::new(INIT))?,"network":init_digest(Path::new(NET))?,"schema":4,"oci":oci::identity()?, "policy":digest(TEMPLATE), "images":digest(PINS),
        "lock":digest(include_str!("../../../Cargo.lock")),
        "binary":digest(fs::read("/proc/self/exe")?)
    });
    if let Some(binding) = hub::boot_binding()? {
        deployment["hosted_boot"] = json!(binding);
    }
    Ok(serde_json::to_string(&deployment)?)
}
fn program(name: &str) -> &'static str {
    if network::enabled(name) {
        "skifflet-net"
    } else if name == "alpine-sleep" {
        "skifflet-init"
    } else if name.starts_with("alpine") || name == "bash" {
        "bin/busybox"
    } else {
        "hello"
    }
}

fn config(
    id: &str,
    name: &str,
    storage: Option<&Attachment>,
    generation: Option<&str>,
    setting: Option<&str>,
) -> String {
    let mut spec: Value =
        serde_json::from_str(&TEMPLATE.replace("@ID@", id)).expect("static OCI policy");
    spec["process"]["args"] = if name.starts_with("alpine") || name == "bash" {
        // The fixed musl loader and cat need file reads. Keep the offline namespace,
        // read-only root, empty capabilities, seccomp allowlist and fixture limits.
        let calls = spec["linux"]["seccomp"]["syscalls"][0]["names"]
            .as_array_mut()
            .unwrap();
        calls.extend(["open", "openat", "lseek", "readv"].map(|call| json!(call)));
        match name {
            "bash" => json!([
                "/bin/busybox",
                "sha256sum",
                "/etc/alpine-release",
                "/usr/local/bin/bash",
                "/usr/local/bin/docker-entrypoint.sh"
            ]),
            "alpine-id" => json!(["/bin/busybox", "id", "-u"]),
            "alpine-sleep" => {
                calls.extend(
                    [
                        "nanosleep",
                        "clock_nanosleep",
                        "fork",
                        "wait4",
                        "rt_sigtimedwait",
                    ]
                    .map(|call| json!(call)),
                );
                spec["linux"]["seccomp"]["syscalls"]
                    .as_array_mut()
                    .unwrap()
                    .push(json!({
                       "names":["kill"],"action":"SCMP_ACT_ALLOW","args":[
                         {"index":0,"value":2,"op":"SCMP_CMP_EQ"},
                         {"index":1,"value":15,"op":"SCMP_CMP_EQ"}
                       ]
                    }));
                json!(["/skifflet-init"])
            }
            _ => json!(["/bin/busybox", "cat", "/etc/alpine-release"]),
        }
    } else if matches!(name, "nginx" | "redis") {
        json!(["/skifflet-net", name])
    } else {
        json!(["/hello"])
    };
    spec["process"]["env"] = json!([
        "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME=/tmp"
    ]);
    if network::enabled(name) {
        let server = matches!(name, network::REDIS | network::NGINX);
        let client = server || matches!(name, network::CLIENT | network::FRONT);
        spec["process"]["args"] = json!([
            "/skifflet-net",
            if client { "client" } else { "web" },
            generation.unwrap_or(id)
        ]);
        if matches!(name, network::DB | network::FRONT) {
            spec["process"]["args"] = json!([
                "/skifflet-net",
                if name == network::DB {
                    "counter-db"
                } else {
                    "counter-web"
                }
            ]);
        }
        if server {
            spec["process"]["args"] = json!(["/skifflet-net", name]);
            let setting = if name == network::REDIS {
                format!("CACHE_LIMIT={}", setting.unwrap_or("8mb"))
            } else {
                format!("SITE_NAME={}", setting.unwrap_or("skifflet"))
            };
            spec["process"]["env"]
                .as_array_mut()
                .unwrap()
                .push(json!(setting));
        }
        let rules = spec["linux"]["seccomp"]["syscalls"].as_array_mut().unwrap();
        let calls = rules[0]["names"].as_array_mut().unwrap();
        calls.extend(["bind", "setsockopt", "getsockopt", "getsockname"].map(|s| json!(s)));
        if client {
            calls.push(json!("connect"));
        }
        if name == network::DB {
            calls.extend(["rename", "renameat", "renameat2", "fsync"].map(|s| json!(s)));
        }
        if name != network::CLIENT {
            calls.extend(["listen", "clock_nanosleep", "nanosleep"].map(|s| json!(s)));
        }
        if server {
            calls.extend(
                [
                    "open",
                    "openat",
                    "lseek",
                    "readv",
                    "pread64",
                    "readlink",
                    "readlinkat",
                    "getcwd",
                    "chdir",
                    "mkdir",
                    "mkdirat",
                    "unlink",
                    "unlinkat",
                    "fchmod",
                    "umask",
                    "getrlimit",
                    "getrusage",
                    "uname",
                    "sysinfo",
                    "sched_getaffinity",
                    "sched_yield",
                    "gettimeofday",
                    "clock_nanosleep",
                    "pipe",
                    "pipe2",
                    "dup",
                    "dup2",
                    "dup3",
                    "socketpair",
                    "getpeername",
                    "epoll_create",
                    "epoll_create1",
                    "epoll_ctl",
                    "epoll_wait",
                    "epoll_pwait",
                    "eventfd2",
                    "select",
                    "pselect6",
                    "fork",
                    "vfork",
                    "wait4",
                    "rt_sigtimedwait",
                    "rt_sigsuspend",
                    "getdents64",
                    "ftruncate",
                    "membarrier",
                    "times",
                    "setitimer",
                    "alarm",
                ]
                .map(|s| json!(s)),
            );
            if name == network::NGINX {
                calls.extend(["pwrite64", "pwritev", "pwritev2"].map(|s| json!(s)));
            }
            // Process creation may share memory or create threads, never namespaces.
            let namespaces = libc::CLONE_NEWNS
                | libc::CLONE_NEWCGROUP
                | libc::CLONE_NEWUTS
                | libc::CLONE_NEWIPC
                | libc::CLONE_NEWUSER
                | libc::CLONE_NEWPID
                | libc::CLONE_NEWNET;
            rules.push(json!({"names":["clone"],"action":"SCMP_ACT_ALLOW","args":[{"index":0,"value":namespaces,"valueTwo":0,"op":"SCMP_CMP_MASKED_EQ"}]}));
            rules.push(json!({"names":["kill"],"action":"SCMP_ACT_ALLOW","args":[{"index":0,"value":2,"op":"SCMP_CMP_EQ"},{"index":1,"value":libc::SIGTERM,"op":"SCMP_CMP_EQ"}]}));
            for proto in [0, libc::IPPROTO_TCP] {
                for flags in [
                    0,
                    libc::SOCK_CLOEXEC,
                    libc::SOCK_NONBLOCK,
                    libc::SOCK_NONBLOCK | libc::SOCK_CLOEXEC,
                ] {
                    if proto == 0 && flags == libc::SOCK_CLOEXEC {
                        continue;
                    }
                    rules.push(json!({"names":["socket"],"action":"SCMP_ACT_ALLOW","args":[{"index":0,"value":libc::AF_INET,"op":"SCMP_CMP_EQ"},{"index":1,"value":libc::SOCK_STREAM|flags,"op":"SCMP_CMP_EQ"},{"index":2,"value":proto,"op":"SCMP_CMP_EQ"}]}));
                }
            }
        }
        for kind in [libc::SOCK_STREAM, libc::SOCK_DGRAM] {
            if client || kind == libc::SOCK_STREAM {
                rules.push(json!({"names":["socket"],"action":"SCMP_ACT_ALLOW","args":[
                    {"index":0,"value":libc::AF_INET,"op":"SCMP_CMP_EQ"},
                    {"index":1,"value":kind|libc::SOCK_CLOEXEC,"op":"SCMP_CMP_EQ"},
                    {"index":2,"value":0,"op":"SCMP_CMP_EQ"}]}));
            }
        }
    }
    if let Some(a) = storage {
        a.configure(&mut spec);
    }
    spec.to_string()
}

fn immutable(path: &Path) -> Result<fs::Metadata> {
    let m = fs::symlink_metadata(path)?;
    ensure!(
        m.uid() == 0 && m.gid() == 0 && (m.is_symlink() || m.mode() & 0o7222 == 0),
        "untrusted image metadata"
    );
    Ok(m)
}

#[derive(Default)]
struct Tree {
    extension: Option<&'static str>,
    extra: Option<&'static str>,
    targets: Vec<String>,
    resolver: bool,
    copy_files: bool,
    entries: Vec<String>,
    bytes: u64,
}
impl Tree {
    // Never traverse a link. Only copy into a new private tree on the same filesystem.
    fn walk(&mut self, src: &Path, rel: &Path, dest: Option<&Path>) -> Result<()> {
        ensure!(rel.components().count() <= 32);
        let path = src.join(rel);
        let m = immutable(&path)?;
        let out = dest.map(|d| d.join(rel));
        let kind = if m.is_dir() {
            if let Some(d) = &out {
                fs::create_dir(d)?;
            }
            for entry in fs::read_dir(&path)? {
                let name = entry?.file_name();
                if rel.as_os_str().is_empty()
                    && ((self.extension.is_some_and(|t| name == t))
                        || self.extra.is_some_and(|t| name == t)
                        || self.targets.iter().any(|t| name == t.as_str()))
                {
                    continue;
                }
                if rel == Path::new("run")
                    && name == "secrets"
                    && self.targets.iter().any(|t| t == "run/secrets")
                {
                    continue;
                }
                if self.resolver && rel == Path::new("etc") && name == "resolv.conf" {
                    continue;
                }
                self.walk(src, &rel.join(name), dest)?;
            }
            if let Some(d) = &out {
                fs::set_permissions(d, fs::Permissions::from_mode(m.mode() & 0o777))?;
                if !self.copy_files {
                    fs::File::open(d)?.sync_all()?;
                }
            }
            "D".into()
        } else if m.is_file() {
            ensure!(
                m.len()
                    <= if hub::policy().is_some() {
                        384 << 20
                    } else {
                        18 << 20
                    }
                    && (!self.copy_files || dest.is_some() || m.nlink() == 1)
            );
            self.bytes += m.len();
            ensure!(
                self.bytes
                    <= if hub::policy().is_some() {
                        384 << 20
                    } else {
                        28 << 20
                    }
            );
            let mut hasher = Sha256::new();
            ensure!(std::io::copy(&mut fs::File::open(&path)?, &mut hasher)? == m.len());
            let hash = format!("{:x}", hasher.finalize());
            if let Some(d) = out {
                if self.copy_files {
                    // The writable layer is never recovered or reused. Verify
                    // every copied byte at admission, without blocking the
                    // controller on a disk flush per disposable file.
                    ensure!(fs::copy(&path, &d)? == m.len());
                } else {
                    fs::hard_link(&path, d)?;
                }
            }
            format!("F{hash}")
        } else {
            ensure!(m.is_symlink());
            let target = fs::read_link(&path)?;
            ensure!(target.is_relative());
            if let Some(d) = out {
                symlink(&target, d)?;
            }
            format!("L{}", target.to_str().context("link encoding")?)
        };
        if !rel.as_os_str().is_empty() {
            let name = rel.to_str().context("path encoding")?;
            ensure!(
                self.entries.len() < if hub::policy().is_some() { 16384 } else { 1024 }
                    && !name.contains('\n')
                    && !kind.contains('\n')
            );
            self.entries
                .push(format!("{name}\0{:o}\0{kind}\n", m.mode() & 0o777));
        } else {
            ensure!(m.is_dir() && m.mode() & 0o777 == 0o555);
        }
        Ok(())
    }
}
pub fn check_new_tree(src: &Path, expected: &str) -> Result<()> {
    let mut tree = Tree::default();
    tree.walk(src, Path::new(""), None)?;
    tree.entries.sort();
    ensure!(
        digest(tree.entries.concat()) == expected,
        "new image root mismatch"
    );
    Ok(())
}
pub fn verify(src: &Path, name: &str) -> Result<String> {
    verify_tree(src, name, None, None)
}
const RESOLVER: &[u8] = b"nameserver 10.42.0.1\noptions timeout:1 attempts:1\n";
fn resolver(i: &Intent) -> &'static [u8] {
    if crate::lan::links(i).is_some_and(|l| !l.networks.contains_key(&0)) {
        b"nameserver 10.42.1.1\noptions timeout:1 attempts:1\n"
    } else {
        RESOLVER
    }
}
fn check_resolver(root: &Path, expected: &[u8]) -> Result<()> {
    ensure!(immutable(&root.join("etc"))?.is_dir());
    let path = root.join("etc/resolv.conf");
    let m = immutable(&path)?;
    ensure!(
        m.is_file()
            && m.nlink() == 1
            && m.mode() & 0o777 == 0o444
            && m.len() == expected.len() as u64
            && fs::read(path)? == expected
    );
    Ok(())
}
fn verify_tree(
    src: &Path,
    name: &str,
    dest: Option<&Path>,
    intent: Option<&Intent>,
) -> Result<String> {
    let storage = intent.and_then(|i| i.storage.as_ref());
    let bundle = intent.is_some() && dest.is_none();
    let expected = pin(image(name)?, "tree")?;
    ensure!(immutable(src)?.is_dir());
    let networked = intent.is_some_and(|i| i.options.network.is_some());
    if networked && bundle {
        check_resolver(src, resolver(intent.unwrap()))?;
    }
    let mut tree = Tree {
        resolver: networked && bundle,
        extension: if bundle && intent.is_some_and(|i| i.supervised()) {
            Some("skifflet-init")
        } else {
            (bundle && extension(name)).then(|| program(name))
        },
        extra: storage.filter(|_| bundle).map(Attachment::target),
        targets: intent
            .filter(|_| bundle)
            .and_then(|i| i.mounts.as_ref())
            .map(mounts::Mounts::targets)
            .unwrap_or_default(),
        copy_files: storage.is_some_and(Attachment::scratch)
            || intent
                .and_then(|i| i.mounts.as_ref())
                .is_some_and(mounts::Mounts::writable),
        ..Tree::default()
    };
    tree.walk(src, Path::new(""), dest)?;
    tree.entries.sort();
    ensure!(
        digest(tree.entries.concat()) == expected,
        "image root mismatch"
    );
    Ok(expected)
}

pub fn inventory() -> Result<Value> {
    let mut items = vec![];
    let tags = hub::dynamic().then(hub::tags).transpose()?;
    for name in NAMES
        .into_iter()
        .filter(|_| hub::policy().is_none())
        .map(str::to_owned)
        .chain(oci::names())
    {
        let name = name.as_str();
        let Some(tree) = store::cached(name)? else {
            continue;
        };
        let mut item = json!({"image":name,"digest":revision(name)?,"tree":tree,"tag":store::bound_tag(name)?,"platform":"linux/amd64",
            "args":if oci::find(name).is_some(){Value::Null}else{serde_json::from_str::<Value>(&config("preview",name,None,None,None))?["process"]["args"].clone()}});
        if let Some(bindings) = &tags {
            item["tags"] = json!(bindings
                .iter()
                .filter(|(_, key)| *key == name)
                .map(|(tag, _)| tag)
                .collect::<Vec<_>>());
        }
        items.push(item);
    }
    Ok(json!({"outcome":"ok","items":items}))
}

pub fn refusal(mode: &str) -> Result<Option<Value>> {
    if !store::location(image(mode)?)?.try_exists()? {
        return Ok(Some(
            json!({"outcome":"rejected","reason":"image missing, use skifflet pull"}),
        ));
    }
    Ok(None)
}

impl Intent {
    pub fn describe_main(&self, view: &mut Value) {
        if let Some(process) = &self.process {
            if let Some(recipe) = &process.recipe {
                view["container"] = json!(recipe.container);
            }
            view["resources"] = json!({"cpu_millis":self.options.cpu_millis,"memory_mib":self.options.memory_mib,"pids":self.options.pids});
            view["environment_keys"] = json!(self.options.keys().collect::<Vec<_>>());
            view["oci"] = json!({"args":process.args,"cwd":process.cwd,"executable":process.executable,"script":process.script,"handoff":process.handoff});
        }
        if let Some(storage) = &self.storage {
            view["storage"] = storage.view();
        }
        if let Some(m) = &self.mounts {
            view["storage"] = m.view();
        }
        view["main_process"] = json!(if self.supervised()
            || matches!(self.profile.as_str(), "alpine-sleep" | "redis" | "nginx")
        {
            "namespace-init"
        } else {
            "application"
        });
    }
    fn source(&self) -> Result<PathBuf> {
        Ok(store::location(image(&self.profile)?)?.join("rootfs"))
    }
    pub fn verify_source(&self) -> Result<String> {
        let tree = store::cached(image(&self.profile)?)?.context("image missing")?;
        binding(&self.profile, tree, extra_path(&self.profile))
    }
    pub fn prepare_root(&self, root: &Path) -> Result<()> {
        fs::create_dir(root.parent().context("bundle path")?)?;
        if let Some(m) = &self.mounts {
            if m.resume(&self.id, root)? {
                // The launcher verifies all immutable bytes and the stored
                // root identity again before the application is released.
                verify_tree(root, &self.profile, None, Some(self))?;
                return Ok(());
            }
        }
        let tree = verify_tree(&self.source()?, &self.profile, Some(root), Some(self))?;
        if self.options.network.is_some() {
            ensure!(immutable(&root.join("etc"))?.is_dir());
            let mut f = fs::File::create_new(root.join("etc/resolv.conf"))?;
            std::io::Write::write_all(&mut f, resolver(self))?;
            f.set_permissions(fs::Permissions::from_mode(0o444))?;
            f.sync_all()?;
            fs::File::open(root.join("etc"))?.sync_all()?;
        }
        if let Some(storage) = &self.storage {
            storage.prepare(root)?;
        }
        if let Some(m) = &self.mounts {
            m.verify(root, true)?;
        }
        if self.supervised() || extension(&self.profile) {
            // systemd may give StateDirectory its own mount even on the same device.
            let target = root.join(if self.supervised() {
                "skifflet-init"
            } else {
                program(&self.profile)
            });
            let mut output = fs::File::create_new(&target)?;
            std::io::copy(&mut fs::File::open(extra_path(&self.profile))?, &mut output)?;
            output.set_permissions(fs::Permissions::from_mode(0o555))?;
            output.sync_all()?;
            fs::File::open(root)?.sync_all()?;
            ensure!(binding(&self.profile, tree.clone(), &target)? == self.fixture);
        }
        ensure!(self.fixture == binding(&self.profile, tree, extra_path(&self.profile))?);
        Ok(())
    }
    pub fn ipc(&self) -> bool {
        self.process
            .as_ref()
            .is_some_and(|p| p.scratch_volume.is_some())
    }
    fn supervised(&self) -> bool {
        self.job_init || self.probe.is_some() || self.ipc()
    }
    pub fn handoff(&self) -> Option<&str> {
        if self.supervised() {
            return None;
        }
        self.process.as_ref()?.handoff.as_deref()
    }
    pub fn executable(&self) -> &str {
        if self.supervised() {
            return "skifflet-init";
        }
        self.process
            .as_ref()
            .map_or_else(|| program(&self.profile), |p| &p.executable)
    }
    pub fn config(&self) -> String {
        if let Some(p) = &self.process {
            let mut spec: Value =
                serde_json::from_str(&TEMPLATE.replace("@ID@", &self.id)).expect("static policy");
            if let Some(path) = &p.scratch_volume {
                let uid = self.mounts.as_ref().map_or(65532, |m| m.uid);
                spec["mounts"].as_array_mut().unwrap().push(json!({"destination":path,"source":"tmpfs","type":"tmpfs","options":["nosuid","nodev","noexec","size=1m","mode=700",format!("uid={uid}"),format!("gid={uid}")]}));
            }
            spec["process"]["args"] = if self.supervised() {
                let mut args = vec![
                    "/skifflet-init".to_owned(),
                    if self.job_init {
                        "child".into()
                    } else if self.ipc() {
                        "interrupt".into()
                    } else {
                        "monitor".into()
                    },
                ];
                if let Some(h) = &self.probe {
                    args.extend([
                        h.interval.to_string(),
                        h.timeout.to_string(),
                        h.grace.to_string(),
                        h.retries.to_string(),
                        h.args.len().to_string(),
                    ]);
                    args.extend(h.args.clone());
                } else if !self.job_init {
                    args.push("0".into());
                }
                args.extend(p.args.clone());
                json!(args)
            } else {
                json!(p.args)
            };
            if self.capture {
                let limit = api::jobs::STREAM;
                spec["process"]["rlimits"]
                    .as_array_mut()
                    .unwrap()
                    .push(json!({"type":"RLIMIT_FSIZE","soft":limit,"hard":limit}));
            }
            spec["process"]["env"] = json!(p.env);
            spec["process"]["cwd"] = json!(p.cwd);
            spec["annotations"] = json!({"org.skifflet.limits":serde_json::to_string(&self.options.controls()).unwrap()});
            let calls = spec["linux"]["seccomp"]["syscalls"][0]["names"]
                .as_array_mut()
                .unwrap();
            calls.extend(
                [
                    "open",
                    "openat",
                    "lseek",
                    "readv",
                    "pread64",
                    "readlink",
                    "readlinkat",
                    "getcwd",
                    "nanosleep",
                    "clock_nanosleep",
                    "uname",
                    "getdents64",
                ]
                .map(|s| json!(s)),
            );
            if self.terminal.is_some() {
                terminal::configure(&mut spec);
            } else if hub::policy().is_some() {
                if self.terminal_job {
                    terminal::devices(&mut spec);
                }
                terminal::command_syscalls(&mut spec);
            }
            if self.options.network.is_some() {
                lan::configure(&mut spec);
            }
            if let Some(a) = &self.storage {
                a.configure(&mut spec);
            }
            if let Some(m) = &self.mounts {
                m.configure(&mut spec);
            }
            if self.ipc() {
                ipc_syscalls(&mut spec);
            } else if self.probe.is_some() {
                probe_devices(&mut spec);
            }
            return spec.to_string();
        }
        config(
            &self.id,
            &self.profile,
            self.storage.as_ref(),
            self.network.as_deref(),
            self.setting.as_deref(),
        )
    }
}

// Private IPC and Unix sockets are confined to this container's IPC,
// mount and network namespaces. No host IPC endpoint is mounted.
fn probe_devices(spec: &mut Value) {
    // readonlyPaths adds nodev. The root-owned private tmpfs can
    // deny directory writes while keeping /dev/null usable.
    let dev = spec["mounts"]
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .find(|m| m["destination"] == "/dev")
        .unwrap();
    dev["options"] = json!(["nosuid", "noexec", "mode=555", "size=1m"]);
    spec["linux"]["readonlyPaths"]
        .as_array_mut()
        .unwrap()
        .retain(|p| p != "/dev");
}
fn ipc_syscalls(spec: &mut Value) {
    probe_devices(spec);
    let rules = spec["linux"]["seccomp"]["syscalls"].as_array_mut().unwrap();
    rules.push(json!({"action":"SCMP_ACT_ALLOW","names":[
        "signalfd","signalfd4","shmget","shmat","shmctl","shmdt","semget","semop","semctl","semtimedop",
        "chmod","fchmodat","link","linkat","rmdir","truncate","preadv","preadv2",
        "fallocate","sync_file_range","setsid","utimensat","alarm"
    ]}));
    rules.push(json!({"action":"SCMP_ACT_ALLOW","names":["socket","socketpair"],"args":[{"index":0,"op":"SCMP_CMP_EQ","value":libc::AF_UNIX}]}));
}
pub fn check_bundle(
    id: &str,
    name: &str,
) -> std::result::Result<PathBuf, Box<dyn std::error::Error>> {
    Ok(verified_bundle(id, name)?)
}
fn verified_bundle(id: &str, name: &str) -> Result<PathBuf> {
    let bundle = env::current_dir()?.join("bundle");
    ensure!(immutable(&bundle)?.is_dir() && immutable(&bundle.join("config.json"))?.is_file());
    let intent: Intent = serde_json::from_slice(&fs::read("intent")?)?;
    ensure!(
        intent.id == id
            && intent.profile == name
            && fs::read_to_string(bundle.join("config.json"))? == intent.config()
    );
    if oci::find(name).is_some() {
        let p = intent.process.as_ref().context("missing OCI process")?;
        ensure!(intent.setting.is_none());
        if intent.supervised() {
            if intent.job_init {
                ensure!(
                    intent.probe.is_none()
                        && !intent.ipc()
                        && p.recipe.is_none()
                        && hub::policy().is_some_and(|p| p.allow_job_init)
                );
            } else {
                ensure!(intent.mounts.is_some() && intent.network.is_some() && p.recipe.is_some());
            }
            ensure!(
                init_digest(&bundle.join("rootfs/skifflet-init"))? == init_digest(Path::new(INIT))?
            );
        }
        if let Some(a) = &intent.storage {
            ensure!(
                a.is_application()
                    && intent.network.is_some()
                    && hub::policy().is_some_and(|p| p.allow_stateful_compose)
            );
        }
        if intent.job_init || intent.service || intent.job_links.is_some() {
            let policy = hub::policy().context("missing standalone policy")?;
            ensure!(
                policy.job_resources()
                    && intent.capture
                    && intent.terminal.is_none()
                    && p.recipe.is_none()
            );
            ensure!(!intent.service || policy.allow_services);
            if let Some(links) = &intent.job_links {
                ensure!(
                    intent.network.is_some()
                        && (1..=2).contains(&links.ports.len())
                        && links
                            .ports
                            .iter()
                            .all(|(&host, &target)| policy
                                .job_port(&api::jobs::Port { host, target }))
                );
            }
        }
        ensure!(intent.network.is_some() == intent.options.network.is_some());
        if let Some(generation) = &intent.network {
            ensure!(token(generation) && intent.terminal.is_none());
        }
        ensure!(
            *p == store::service_process(
                name,
                &p.replacement,
                intent.terminal.is_some(),
                &intent.options,
                p.recipe.as_ref()
            )?,
            "image process changed"
        );
    } else {
        ensure!(intent.process.is_none() && intent.terminal.is_none());
    }
    let root = bundle.join("rootfs");
    if let Some(m) = &intent.mounts {
        ensure!(intent.storage.is_none() && intent.process.is_some());
        if m.is_standalone() {
            ensure!(
                intent.capture
                    && intent.terminal.is_none()
                    && intent.process.as_ref().is_some_and(|p| p.recipe.is_none())
            );
        } else {
            ensure!(intent.network.is_some());
        }
        m.verify(&root, false)?;
    }
    let tree = verify_tree(&root, name, None, Some(&intent))?;
    if let Some(a) = intent.storage.as_ref() {
        a.verify(&root)?;
    }
    ensure!(binding(name, tree, &root.join(program(name)))? == env::var("STAGE1_FIXTURE")?);
    Ok(bundle)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn private_ipc_keeps_devices_and_namespaces_scoped() {
        let mut spec: Value = serde_json::from_str(TEMPLATE).unwrap();
        ipc_syscalls(&mut spec);
        let dev = spec["mounts"]
            .as_array()
            .unwrap()
            .iter()
            .find(|m| m["destination"] == "/dev")
            .unwrap();
        assert_eq!(dev["type"], "tmpfs");
        assert!(dev["options"]
            .as_array()
            .unwrap()
            .contains(&json!("mode=555")));
        assert!(spec["linux"]["namespaces"]
            .as_array()
            .unwrap()
            .contains(&json!({"type":"ipc"})));
        let rules = spec["linux"]["seccomp"]["syscalls"].to_string();
        assert!(
            rules.contains("signalfd4") && !rules.contains("mknod") && !rules.contains("setns")
        );
    }
    #[test]
    fn network_profiles_require_separate_namespaces_and_fixed_roles() {
        for mode in [network::CLIENT, network::WEB, network::PUBLISHED] {
            let spec: Value =
                serde_json::from_str(&config("invocation", mode, None, Some("generation"), None))
                    .unwrap();
            assert_eq!(spec["process"]["args"][2], "generation");
            assert_eq!(spec["root"]["readonly"], true);
            assert!(spec["linux"]["namespaces"]
                .as_array()
                .unwrap()
                .contains(&json!({"type":"network"})));
            let rules = spec["linux"]["seccomp"]["syscalls"].as_array().unwrap();
            assert_eq!(rules.len(), if mode == network::CLIENT { 3 } else { 2 });
            assert_eq!(rules[1]["args"][0]["value"], libc::AF_INET);
        }
        assert!(resolve("bash", &["--network", "lab", "--", "web"]).is_none());
    }
    #[test]
    fn only_init_can_signal_the_child() {
        for name in ["alpine", "hello-world", "alpine-id", "alpine-sleep"] {
            let spec: Value = serde_json::from_str(&config("abc", name, None, None, None)).unwrap();
            let rules = spec["linux"]["seccomp"]["syscalls"].as_array().unwrap();
            let init = name == "alpine-sleep";
            assert_eq!(
                rules[0]["names"]
                    .as_array()
                    .unwrap()
                    .contains(&json!("fork")),
                init
            );
            assert_eq!(spec["process"]["args"][0] == "/skifflet-init", init);
            if init {
                assert_eq!(rules[1]["names"], json!(["kill"]));
                assert_eq!(rules[1]["args"][0]["value"], 2);
                assert_eq!(rules[1]["args"][1]["value"], 15);
            } else {
                assert_eq!(rules.len(), 1);
            }
        }
    }

    #[test]
    fn commands_are_fixed_and_offline() {
        for name in NAMES
            .into_iter()
            .filter(|_| hub::policy().is_none())
            .map(str::to_owned)
            .chain(oci::names())
        {
            let name = name.as_str();
            let spec: Value = serde_json::from_str(&config("abc", name, None, None, None)).unwrap();
            assert_eq!(spec["process"]["user"]["uid"], 65532);
            assert_eq!(spec["root"]["readonly"], true);
            assert_eq!(spec["process"]["args"][0], format!("/{}", program(name)));
            assert!(spec["linux"]["namespaces"]
                .as_array()
                .unwrap()
                .contains(&json!({"type":"network"})));
            assert_eq!(spec["linux"]["seccomp"]["defaultAction"], "SCMP_ACT_ERRNO");
            assert_eq!(revision(name).unwrap().len(), 71);
        }
        assert!(resolve("alpine:latest", &[]).is_none());
        assert!(revision("../alpine").is_err());
        assert!(resolve("alpine", &["sh"]).is_none());
        assert!(resolve("hello-world", &["sleep", "8"]).is_none());
        assert!(resolve("alpine-id", &[]).is_none());
        assert_eq!(resolve("alpine", &["id", "-u"]), Some("alpine-id"));
    }
}
