//! Reviewed Linux/amd64 admission. No request can supply paths, argv or OCI JSON.
use super::*;
use engine::Intent;
use std::os::unix::fs::{symlink, PermissionsExt};

const PINS: &str = include_str!("../images.json");
const INIT: &str = "/opt/skifflet-v020d4/skifflet-init";
fn init_digest(path: &Path) -> Result<String> {
    let m = immutable(path)?;
    ensure!(
        m.is_file() && m.mode() & 0o777 == 0o555 && m.len() < 2 << 20,
        "unexpected init"
    );
    Ok(digest(fs::read(path)?))
}
fn binding(name: &str, tree: String, path: &Path) -> Result<String> {
    if name != "alpine-sleep" {
        return Ok(tree);
    }
    Ok(digest(format!("{tree}:{}", init_digest(path)?)))
}
pub const NAMES: [&str; 3] = ["hello-world", "alpine", "bash"];

pub fn resolve(name: &str, command: &[&str]) -> Option<&'static str> {
    match (name, command) {
        ("hello-world", []) => Some("hello-world"),
        ("bash", []) => Some("bash"),
        ("alpine", []) => Some("alpine"),
        ("alpine", ["id", "-u"]) => Some("alpine-id"),
        ("alpine", ["sleep", "8"]) => Some("alpine-sleep"),
        _ => None,
    }
}
pub fn image(mode: &str) -> Result<&'static str> {
    match mode {
        "bash" => Ok("bash"),
        "hello-world" => Ok("hello-world"),
        "alpine" | "alpine-id" | "alpine-sleep" => Ok("alpine"),
        _ => anyhow::bail!("unreviewed profile"),
    }
}
pub fn pin(name: &str, field: &str) -> Result<String> {
    let pins: Value = serde_json::from_str(PINS)?;
    Ok(pins[name][field]
        .as_str()
        .ok_or(anyhow::anyhow!("unreviewed image"))?
        .to_owned())
}
pub fn revision(name: &str) -> Result<String> {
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
    Ok(serde_json::to_string(&json!({
        "identity":fs::read_to_string(Path::new(BASE).join("identity"))?,
        "init":init_digest(Path::new(INIT))?,"schema":2, "policy":digest(TEMPLATE), "images":digest(PINS),
        "lock":digest(include_str!("../../../Cargo.lock")),
        "binary":digest(fs::read("/proc/self/exe")?)
    }))?)
}
fn program(name: &str) -> &'static str {
    if name == "alpine-sleep" {
        "skifflet-init"
    } else if name.starts_with("alpine") || name == "bash" {
        "bin/busybox"
    } else {
        "hello"
    }
}

fn config(id: &str, name: &str) -> String {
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
    } else {
        json!(["/hello"])
    };
    spec["process"]["env"] = json!([
        "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME=/tmp"
    ]);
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
    bundle_init: bool,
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
                if self.bundle_init && rel.as_os_str().is_empty() && name == "skifflet-init" {
                    continue;
                }
                self.walk(src, &rel.join(name), dest)?;
            }
            if let Some(d) = &out {
                fs::set_permissions(d, fs::Permissions::from_mode(m.mode() & 0o777))?;
                fs::File::open(d)?.sync_all()?;
            }
            "D".into()
        } else if m.is_file() {
            ensure!(m.len() <= 16 << 20);
            self.bytes += m.len();
            ensure!(self.bytes <= 16 << 20);
            let hash = digest(fs::read(&path)?);
            if let Some(d) = out {
                fs::hard_link(&path, d)?;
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
            ensure!(self.entries.len() < 1024 && !name.contains('\n') && !kind.contains('\n'));
            self.entries
                .push(format!("{name}\0{:o}\0{kind}\n", m.mode() & 0o777));
        } else {
            ensure!(m.is_dir() && m.mode() & 0o777 == 0o555);
        }
        Ok(())
    }
}
pub fn verify(src: &Path, name: &str, dest: Option<&Path>, bundle_init: bool) -> Result<String> {
    let expected = pin(image(name)?, "tree")?;
    ensure!(immutable(src)?.is_dir());
    let mut tree = Tree {
        bundle_init,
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
    for name in NAMES {
        let Some(tree) = store::cached(name)? else {
            continue;
        };
        items.push(
            json!({"image":name,"digest":revision(name)?,"tree":tree,"tag":store::bound_tag(name)?,"platform":"linux/amd64",
            "args":serde_json::from_str::<Value>(&config("preview",name))?["process"]["args"]}),
        );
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
        view["main_process"] = json!(if self.profile == "alpine-sleep" {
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
        binding(&self.profile, tree, Path::new(INIT))
    }
    pub fn prepare_root(&self, root: &Path) -> Result<()> {
        fs::create_dir(root.parent().context("bundle path")?)?;
        let tree = verify(&self.source()?, &self.profile, Some(root), false)?;
        if self.profile == "alpine-sleep" {
            // systemd may give StateDirectory its own mount even on the same device.
            let target = root.join("skifflet-init");
            let mut output = fs::File::create_new(&target)?;
            std::io::copy(&mut fs::File::open(INIT)?, &mut output)?;
            output.set_permissions(fs::Permissions::from_mode(0o555))?;
            output.sync_all()?;
            fs::File::open(root)?.sync_all()?;
            ensure!(binding(&self.profile, tree.clone(), &target)? == self.fixture);
        }
        ensure!(self.fixture == binding(&self.profile, tree, Path::new(INIT))?);
        Ok(())
    }
    pub fn executable(&self) -> &'static str {
        program(&self.profile)
    }
    pub fn config(&self) -> String {
        config(&self.id, &self.profile)
    }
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
    ensure!(fs::read_to_string(bundle.join("config.json"))? == config(id, name));
    let root = bundle.join("rootfs");
    let tree = verify(&root, name, None, name == "alpine-sleep")?;
    ensure!(binding(name, tree, &root.join("skifflet-init"))? == env::var("STAGE1_FIXTURE")?);
    Ok(bundle)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_init_can_signal_the_child() {
        for name in ["alpine", "hello-world", "alpine-id", "alpine-sleep"] {
            let spec: Value = serde_json::from_str(&config("abc", name)).unwrap();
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
        for name in NAMES {
            let spec: Value = serde_json::from_str(&config("abc", name)).unwrap();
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
