//! ADR 0093. Dedicated lab profile. No administrative operations.
use super::*;
use serde::Deserialize;
use std::os::unix::fs::{chown, PermissionsExt};
use std::sync::OnceLock;

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Limits {
    cpu_millis: u16,
    memory_mib: u16,
    pids: u16,
}
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct File {
    version: u8,
    client_uid: u32,
    repositories: Vec<String>,
    run_as: u32,
    pub max_workloads: usize,
    ports: [u16; 2],
    limits: Limits,
}
static CONFIG: OnceLock<File> = OnceLock::new();
pub fn policy() -> Option<&'static File> {
    CONFIG.get()
}
fn hex(s: &str, n: usize) -> bool {
    s.len() == n
        && s.bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
}
impl File {
    pub fn verify_account(&self) -> Result<()> {
        let account = std::process::Command::new("/usr/bin/id")
            .args(["-u", "trustcode-cloud-agent"])
            .env_clear()
            .output()?;
        ensure!(
            account.status.success()
                && std::str::from_utf8(&account.stdout)?
                    .trim()
                    .parse::<u32>()?
                    == self.client_uid,
            "delegated UID does not match the installed agent account"
        );
        Ok(())
    }

    pub fn image_limit(&self) -> usize {
        2 * self.max_workloads + 1
    }
    fn check(&self) -> Result<()> {
        ensure!(
            self.version == 1 && (100..=59999).contains(&self.client_uid) && self.run_as == 65532
        );
        ensure!(
            (1..=20).contains(&self.max_workloads)
                && self.ports[0] >= 1024
                && self.ports[0] <= self.ports[1]
                && usize::from(self.ports[1] - self.ports[0]) + 1 >= self.max_workloads
        );
        ensure!(
            (50..=1000).contains(&self.limits.cpu_millis)
                && (16..=256).contains(&self.limits.memory_mib)
                && self.limits.pids == 64
        );
        ensure!((1..=32).contains(&self.repositories.len()));
        for repo in &self.repositories {
            let (host, path) = repo.split_once('/').context("registry")?;
            ensure!(
                host.contains('.')
                    && repo.len() <= 108
                    && host.split('.').chain(path.split('/')).all(|s| !s.is_empty()
                        && s.as_bytes()[0].is_ascii_alphanumeric()
                        && s.bytes().all(|b| b.is_ascii_lowercase()
                            || b.is_ascii_digit()
                            || b"_-".contains(&b)))
            );
        }
        Ok(())
    }
    pub fn image(&self, s: &str) -> bool {
        s.split_once("@sha256:")
            .is_some_and(|(repo, id)| hex(id, 64) && self.repositories.iter().any(|r| r == repo))
    }
    pub fn model(&self, m: &Value) -> Result<()> {
        let name = m["name"].as_str().context("name")?;
        ensure!(name.strip_prefix("tcc-").is_some_and(|h| hex(h, 32)));
        let web = &m["services"]["web"];
        ensure!(web["image"].as_str().is_some_and(|i| self.image(i)));
        let p = &web["ports"][0];
        let port: u16 = p["published"].as_str().context("port")?.parse()?;
        ensure!((self.ports[0]..=self.ports[1]).contains(&port));
        let parsed = api::OciProject::parse(m)?;
        let opts = &parsed.jobs.first().context("web")?.options;
        ensure!(
            opts.cpu_millis >= 50
                && opts.cpu_millis <= self.limits.cpu_millis
                && opts.memory_mib <= self.limits.memory_mib
                && opts.pids == 64
        );
        let mut expected = json!({
            "name": name,
            "networks": {"private": {
                "name": format!("{name}_private"), "internal": true, "driver": "bridge", "ipam": {}
            }},
            "services": {"web": {
                "image": web["image"], "command": null, "entrypoint": null,
                "pull_policy": "never", "read_only": true,
                "mem_limit": format!("{}m", opts.memory_mib),
                "cpus": format!("{}.{:03}", opts.cpu_millis/1000, opts.cpu_millis%1000),
                "pids_limit": 64, "networks": {"private": null},
                "ports": [{"host_ip": "127.0.0.1", "published": port.to_string(),
                    "target": p["target"], "mode": "ingress", "protocol": "tcp"}]
            }}
        });
        if let Some(vars) = web.get("environment") {
            ensure!(vars.as_object().is_some_and(
                |v| !v.is_empty() && v.keys().all(|k| k != "PATH" && !k.starts_with("LD_"))
            ));
            expected["services"]["web"]["environment"] = vars.clone();
        }
        ensure!(*m == expected, "noncanonical model");
        Ok(())
    }
}
pub fn decode(bytes: &[u8]) -> Result<hub::Policy> {
    ensure!(cfg!(feature = "cloud-lab"));
    let file: File = serde_json::from_slice(bytes)?;
    file.check()?;
    let p = serde_json::from_value(
        json!({"repositories":file.repositories,"require_digest":true,"allow_defaults":false,"allow_commands":false,"allow_terminal":false,"allow_private_network":true,"allow_loopback_publish":true,"allow_oci_compose":true}),
    )?;
    CONFIG
        .set(file)
        .map_err(|_| anyhow::anyhow!("already configured"))?;
    Ok(p)
}
pub fn grant() -> Option<&'static hub::Grant> {
    static WEB: OnceLock<hub::Grant> = OnceLock::new();
    policy().map(|f| {
        WEB.get_or_init(|| hub::Grant {
            output: None,
            users: [("web".into(), f.run_as)].into(),
            secrets: Default::default(),
        })
    })
}
const SOCKET: &str = "/run/skifflet/delegated.sock";
pub fn bind() -> Result<Option<UnixListener>> {
    let Some(d) = policy() else { return Ok(None) };
    ensure!(lan::offline() && hub::current() && cfg!(feature = "cloud-lab"));
    let dir = Path::new(SOCKET).parent().unwrap();
    let m = dir.symlink_metadata()?;
    ensure!(m.is_dir() && m.uid() == 0 && m.gid() == 0 && m.mode() & 0o7777 == 0o755);
    use std::os::unix::fs::FileTypeExt;
    match fs::symlink_metadata(SOCKET) {
        Ok(stale) => {
            ensure!(stale.file_type().is_socket() && stale.uid() == d.client_uid);
            fs::remove_file(SOCKET)?;
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(e.into()),
    }
    let l = UnixListener::bind(SOCKET)?;
    chown(SOCKET, Some(d.client_uid), None)?;
    fs::set_permissions(SOCKET, fs::Permissions::from_mode(0o600))?;
    l.set_nonblocking(true)?;
    Ok(Some(l))
}
pub fn exchange(
    sock: &mut UnixStream,
    session: &api::Session,
    e: &engine::Engine,
    pulls: &mut store::Pulls,
) -> Result<()> {
    let d = policy().context("no delegation")?;
    api::require_uid(sock, d.client_uid)?;
    let mut hello: api::Session = serde_json::from_value(serde_json::to_value(session)?)?;
    hello.scope = "delegated".into();
    hello.capabilities = vec![
        "compose-delegation:1".into(),
        format!("compose-policy:{}", hub::epoch().context("epoch")?),
    ];
    let denied = || json!({"outcome":"denied","reason":"outside delegation"});
    let result = match negotiate(sock, &hello) {
        Ok(Some(op)) if hub::current() => match op {
            Operation::Info {} => Ok(json!({"outcome":"ok","build":env!("CARGO_PKG_VERSION")})),
            Operation::Pull { image } if d.image(&image) => pulls.delegated_pull(e, d, &image),
            Operation::Pullstatus { ref image, .. } if d.image(image) => {
                dispatch(e, session, pulls, op)
            }
            Operation::Catalog { project }
                if project.is_none()
                    || project
                        .as_deref()
                        .is_some_and(|n| n.strip_prefix("tcc-").is_some_and(|h| hex(h, 32))) =>
            {
                let mut stmt=e.db.prepare("SELECT project FROM oci_projects WHERE phase!='down' AND (?1 IS NULL OR project=?1) ORDER BY project")?;
                let items = stmt
                    .query_map([project], |row| {
                        Ok(json!({"project":row.get::<_,String>(0)?}))
                    })?
                    .collect::<rusqlite::Result<Vec<_>>>()?;
                Ok(json!({"outcome":"ok","items":items}))
            }
            Operation::Compose {
                mut project,
                action,
            } => {
                let allowed = match &action {
                    api::ComposeAction::Up { .. } => {
                        project
                            .as_object_mut()
                            .and_then(|m| m.remove("_policy"))
                            .as_ref()
                            .and_then(Value::as_str)
                            == hub::epoch()
                    }
                    api::ComposeAction::Down { .. } | api::ComposeAction::Ps {} => true,
                    _ => false,
                };
                if allowed && d.model(&project).is_ok() {
                    if matches!(action, api::ComposeAction::Up { .. }) {
                        project["_policy"] = json!(hub::epoch());
                    }
                    e.oci_compose(session, project, action)
                } else {
                    Ok(denied())
                }
            }
            _ => Ok(denied()),
        },
        _ => Ok(denied()),
    };
    let mut reply = result.unwrap_or_else(|err| {
        eprintln!("delegated request: {err:#}");
        json!({"outcome":"unavailable"})
    });
    if reply["outcome"] == "conflict" && reply.get("code").is_none() {
        reply["code"] = json!("state_conflict");
    }
    reply["version"] = json!(api::VERSION);
    api::send(sock, &reply, api::MAX_REPLY)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bounded_delegation_budgets() {
        for (n, expected) in [
            (0, None),
            (1, Some(3)),
            (3, Some(7)),
            (20, Some(41)),
            (21, None),
        ] {
            let d: File = serde_json::from_value(json!({
                "version":1, "client_uid":990, "run_as":65532,
                "repositories":["registry.example/acme/site"], "ports":[20000,20099],
                "max_workloads":n, "limits":{"cpu_millis":250,"memory_mib":64,"pids":64}
            }))
            .unwrap();
            assert_eq!(d.check().ok().map(|_| d.image_limit()), expected);
        }
    }
}
