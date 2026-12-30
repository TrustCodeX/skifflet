//! Validate the normalized OCI Compose subset independently of YAML or host state.
use crate::Launch;
use anyhow::{ensure, Context, Result};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::BTreeMap;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Model {
    name: String,
    services: BTreeMap<String, Service>,
    networks: BTreeMap<String, Value>,
    #[serde(default)]
    volumes: BTreeMap<String, Value>,
    secrets: Option<Value>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Service {
    image: String,
    command: Option<Vec<String>>,
    entrypoint: Option<Vec<String>>,
    pull_policy: String,
    read_only: bool,
    user: Option<String>,
    networks: Value,
    #[serde(default)]
    depends_on: BTreeMap<String, Value>,
    #[serde(default)]
    ports: Vec<Value>,
    #[serde(default)]
    environment: BTreeMap<String, String>,
    mem_limit: Option<String>,
    pids_limit: Option<u16>,
    cpus: Option<String>,
    restart: Option<String>,
    #[serde(default)]
    volumes: Vec<Value>,
    healthcheck: Option<Value>,
    secrets: Option<Vec<String>>,
}
pub fn compose_bind() -> Value {
    json!({"type":"bind","source":"/srv/skifflet-v0160/input","target":"/input","read_only":true,"bind":{"create_host_path":false}})
}
#[derive(serde::Serialize, Deserialize, Debug, Clone, Copy, PartialEq)]
pub enum Probe {
    Http(u16),
    Postgres,
    Web,
}
impl Probe {
    pub fn http_port(self) -> Option<u16> {
        match self {
            Self::Http(p) => Some(p),
            _ => None,
        }
    }
}
pub struct Job {
    pub secret: Option<String>,
    pub mounts: BTreeMap<String, String>,
    pub bind: bool,
    pub uid: u32,
    pub shell_entry: bool,
    pub name: String,
    pub image: String,
    pub command: Vec<String>,
    pub options: Launch,
    pub volume: Option<String>,
    pub writable: bool,
    pub probe: Option<Probe>,
    pub wait_healthy: bool,
    pub retries: u8,
}
pub struct OciProject {
    pub name: String,
    pub network: String,
    pub jobs: Vec<Job>,
}

fn key(s: &str) -> bool {
    (1..=63).contains(&s.len())
        && s.as_bytes()[0].is_ascii_alphanumeric()
        && s.bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"_-".contains(&b))
}

impl OciProject {
    pub fn extended(&self) -> bool {
        self.jobs.iter().any(|j| {
            j.bind
                || j.shell_entry
                || j.mounts.contains_key("/reports")
                || j.writable && !j.mounts.is_empty()
        }) || self.jobs.iter().map(|j| j.mounts.len()).sum::<usize>() > 1
            || self.jobs.len() == 2 && self.jobs[0].image == self.jobs[1].image
    }
    pub fn stateful(&self) -> bool {
        self.extended()
            || self
                .jobs
                .iter()
                .any(|j| j.volume.is_some() || j.writable || j.probe.is_some() || j.retries > 0)
    }
    pub fn parse(value: &Value) -> Result<Self> {
        let Model {
            name,
            mut services,
            networks,
            mut volumes,
            secrets,
        } = serde_json::from_value(value.clone()).context("invalid OCI Compose fields")?;
        ensure!(
            key(&name) && (1..=2).contains(&services.len()),
            "expected a named project with one or two services"
        );
        ensure!(networks.len() == 1, "expected one project network");
        let (net, decl) = networks.into_iter().next().unwrap();
        let network = format!("{name}_{net}");
        ensure!(
            key(&net)
                && (decl == json!({"name":network,"ipam":{}}) && net == "default"
                    || decl == json!({"name":network,"ipam":{},"driver":"bridge","internal":true})),
            "expected an isolated project network"
        );
        let mut jobs = vec![];
        let mut published = false;
        ensure!(volumes.len() <= 2, "at most two volumes");
        let mut bound = false;
        while !services.is_empty() {
            let id = services
                .iter()
                .find(|(_, s)| {
                    s.depends_on
                        .keys()
                        .all(|d| jobs.iter().any(|j: &Job| j.name == *d))
                })
                .map(|(id, _)| id.clone())
                .context("missing or cyclic service dependency")?;
            let s = services.remove(&id).unwrap();
            let mut wait_healthy = false;
            for (provider, edge) in s.depends_on {
                if edge == json!({"condition":"service_healthy","required":true}) {
                    ensure!(
                        jobs.iter().any(|j| j.name == provider && j.probe.is_some()),
                        "service_healthy requires a monitored provider"
                    );
                    wait_healthy = true;
                } else {
                    ensure!(
                        edge == json!({"condition":"service_started","required":true}),
                        "unsupported dependency"
                    );
                }
            }
            ensure!(
                s.networks == json!({(net.clone()):null}),
                "service must join the project network"
            );
            ensure!(s.pull_policy == "never", "require pull_policy never");
            let retries = match s.restart.as_deref() {
                None | Some("no") => 0,
                Some("on-failure:1") => 1,
                Some("on-failure:2") => 2,
                _ => anyhow::bail!("unsupported restart budget"),
            };
            let probe = if let Some(h) = s.healthcheck {
                if s.secrets.is_some() {
                    let (kind, test) = match id.as_str() {
                        "db" => (
                            Probe::Postgres,
                            json!([
                                "CMD",
                                "/usr/local/bin/pg_isready",
                                "-q",
                                "-h",
                                "127.0.0.1",
                                "-U",
                                "postgres",
                                "-d",
                                "postgres"
                            ]),
                        ),
                        "web" => (
                            Probe::Web,
                            json!(["CMD", "/skifflet-init", "probe-http", "8080"]),
                        ),
                        _ => anyhow::bail!("unknown probe consumer"),
                    };
                    ensure!(
                        h == json!({"test":test,"interval":"1s","timeout":"1s","retries":2}),
                        "unsupported executable check"
                    );
                    Some(kind)
                } else {
                    let port = h["test"][3]
                        .as_str()
                        .context("missing HTTP port")?
                        .parse::<u16>()?;
                    ensure!(
                        port >= 1024
                            && h == json!({"test":["CMD","/skifflet-init","probe-http",port.to_string()],"interval":"1s","timeout":"1s","retries":2}),
                        "unsupported healthcheck"
                    );
                    Some(Probe::Http(port))
                }
            } else {
                None
            };
            let shell_entry = s.entrypoint.is_some();
            let uid = match (s.user.as_deref(), s.entrypoint.as_ref()) {
                (None, None) => 65532,
                (Some(user @ ("70:70" | "65532:65532")), Some(args))
                    if args == &["/bin/sh"]
                        && s.command
                            .as_ref()
                            .is_some_and(|a| a.len() == 2 && a[0] == "-ec")
                        && (probe.is_none() || s.secrets.is_some()) =>
                {
                    if user == "70:70" {
                        70
                    } else {
                        65532
                    }
                }
                _ => anyhow::bail!("unsupported service identity or entrypoint"),
            };
            let mut mounts = BTreeMap::new();
            let mut bind = false;
            for m in &s.volumes {
                if *m == compose_bind() {
                    ensure!(!bound, "duplicate input bind");
                    bound = true;
                    bind = true;
                    continue;
                }
                let target = m["target"].as_str().context("expected mount target")?;
                let source = m["source"].as_str().context("missing volume")?;
                let label = format!("{name}_{source}");
                ensure!(
                    matches!(target, "/data" | "/reports")
                        && key(source)
                        && key(&label)
                        && (*m == json!({"type":"volume","source":source,"target":target})
                            || *m
                                == json!({"type":"volume","source":source,"target":target,"volume":{}})),
                    "unsupported named mount"
                );
                let decl = volumes
                    .remove(source)
                    .context("undeclared or shared volume")?;
                ensure!(
                    decl == json!({"name":label}) || decl == json!({"name":label,"driver":"local"}),
                    "expected project-local volume"
                );
                ensure!(
                    mounts.insert(target.to_string(), label).is_none(),
                    "duplicate mount target"
                );
            }
            let volume = mounts.get("/data").cloned();
            let (repo, hash) = s
                .image
                .split_once("@sha256:")
                .context("use a platform digest")?;
            ensure!(
                !repo.is_empty()
                    && s.image.len() <= 180
                    && repo.bytes().all(|b| b.is_ascii_lowercase()
                        || b.is_ascii_digit()
                        || b"./_-".contains(&b))
                    && hash.len() == 64
                    && hash
                        .bytes()
                        .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase()),
                "expected digest-pinned images"
            );
            let mut options = Launch {
                network: Some("private".into()),
                name: Some(id.clone()),
                ..Default::default()
            };
            if let Some(m) = s.mem_limit {
                options.memory_mib = m
                    .strip_suffix(['m', 'M'])
                    .context("mem_limit requires MiB suffix m")?
                    .parse()?;
            }
            if let Some(c) = s.cpus {
                options.cpu_millis = crate::cpu(&c)?;
            }
            if let Some(n) = s.pids_limit {
                options.pids = n;
            }
            for (k, v) in s.environment {
                ensure!(
                    crate::valid_name(&k) && !v.contains('$'),
                    "literal environment required"
                );
                options.env.push(format!("{k}={v}"));
            }
            for port in s.ports {
                let target = port["target"].as_u64().context("invalid TCP target")?;
                ensure!(
                    !published
                        && port
                            == json!({"host_ip":"127.0.0.1","published":"18080","target":target,"mode":"ingress","protocol":"tcp"}),
                    "expected one guest loopback TCP mapping"
                );
                options.publish = Some(format!("127.0.0.1:18080:{target}"));
                published = true;
            }
            options.validate()?;
            ensure!(
                s.command
                    .as_ref()
                    .is_none_or(|cmd| (1..=32).contains(&cmd.len())
                        && cmd.iter().all(|a| a.len() <= 256
                            && !a.contains('$')
                            && !a.chars().any(char::is_control))),
                "expected literal command list"
            );
            let secret = match s.secrets {
                None => None,
                Some(list) => {
                    ensure!(list.len() == 1, "expected one secret");
                    list.into_iter().next()
                }
            };
            jobs.push(Job {
                secret,
                name: id,
                image: s.image,
                command: s.command.unwrap_or_default(),
                options,
                volume,
                mounts,
                uid,
                shell_entry,
                bind,
                writable: !s.read_only,
                probe,
                wait_healthy,
                retries,
            });
        }
        if secrets.is_some() || jobs.iter().any(|j| j.secret.is_some()) {
            ensure!(
                secrets == Some(json!({"password":{"external":true},"pgpass":{"external":true}})),
                "unknown secret declarations"
            );
            let [db, web] = jobs.as_slice() else {
                anyhow::bail!("credential profile requires two services")
            };
            ensure!(
                name == "billing"
                    && db.image == web.image
                    && db.name == "db"
                    && web.name == "web"
                    && db.secret.as_deref() == Some("password")
                    && web.secret.as_deref() == Some("pgpass")
                    && db.probe == Some(Probe::Postgres)
                    && web.probe == Some(Probe::Web)
                    && web.wait_healthy
                    && db.uid == 70
                    && web.uid == 65532
                    && db.shell_entry
                    && web.shell_entry
                    && db.command == ["-ec", "exec /bin/sh /input/init.sh"]
                    && web.command == ["-ec", "exec /skifflet-app"]
                    && db.bind
                    && !web.bind
                    && db.mounts.len() == 1
                    && db.volume.as_deref() == Some("billing_database")
                    && web.mounts.is_empty()
                    && !db.writable
                    && !web.writable
                    && db.options.publish.is_none()
                    && web.options.target()? == Some(8080)
                    && db.options.env.is_empty()
                    && web.options.keys().eq(["SITE_NAME"])
                    && web.options.env[0]
                        .strip_prefix("SITE_NAME=")
                        .is_some_and(|v| (1..=32).contains(&v.len())
                            && v.bytes()
                                .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b)))
                    && db.retries == 0
                    && web.retries == 0,
                "unapproved credential consumer"
            );
        }
        ensure!(volumes.is_empty(), "unused volume declaration");
        Ok(Self {
            name,
            network,
            jobs,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn service(c: char) -> Value {
        json!({"image":format!("demo@sha256:{}",c.to_string().repeat(64)),"pull_policy":"never","read_only":true,"networks":{"default":null}})
    }
    #[test]
    fn stateful_contract_is_exclusive_and_ordered() {
        let mut model = json!({"name":"demo","networks":{"default":{"name":"demo_default","ipam":{}}},"volumes":{"db":{"name":"demo_db"}},"services":{"api":service('a'),"store":service('b')}});
        let mount = json!([{"type":"volume","source":"db","target":"/data","volume":{}}]);
        let store = &mut model["services"]["store"];
        store["volumes"] = mount.clone();
        store["healthcheck"] = json!({"test":["CMD","/skifflet-init","probe-http","7070"],"interval":"1s","timeout":"1s","retries":2});
        let api = &mut model["services"]["api"];
        api["depends_on"] = json!({"store":{"condition":"service_healthy","required":true}});
        api["restart"] = json!("on-failure:2");
        api["read_only"] = json!(false);
        let m = OciProject::parse(&model).unwrap();
        assert!(m.stateful() && m.jobs[1].writable && m.jobs[1].wait_healthy);
        assert_eq!(m.jobs[0].volume.as_deref(), Some("demo_db"));
        assert_eq!(m.jobs[1].retries, 2);
        for (path, bad) in [
            ("/volumes/db/name", json!("other_db")),
            ("/services/store/healthcheck", Value::Null),
            ("/services/store/healthcheck/test/3", json!("80")),
            ("/services/store/volumes/0/target", json!("/etc")),
        ] {
            let mut v = model.clone();
            *v.pointer_mut(path).unwrap() = bad;
            assert!(OciProject::parse(&v).is_err());
        }
        model["services"]["api"]["read_only"] = json!(true);
        model["services"]["api"]["volumes"] = mount;
        assert!(OciProject::parse(&model).is_err());
    }
    #[test]
    fn mounts_are_exclusive_and_operator_scoped() {
        let mut m = json!({"name":"demo","networks":{"default":{"name":"demo_default","ipam":{}}},"services":{"db":service('a'),"client":service('a')},"volumes":{"db":{"name":"demo_db"},"out":{"name":"demo_out"}}});
        m["services"]["db"]["volumes"] = json!([{"type":"volume","source":"db","target":"/data"},{"type":"volume","source":"out","target":"/reports"}]);
        m["services"]["client"]["volumes"] = json!([compose_bind()]);
        assert!(OciProject::parse(&m).unwrap().extended());
        for (key, value) in [
            ("source", json!("/tmp")),
            ("target", json!("/data/child")),
            ("read_only", json!(false)),
            ("bind", json!({"create_host_path":true})),
        ] {
            let mut bad = m.clone();
            bad["services"]["client"]["volumes"][0][key] = value;
            assert!(OciProject::parse(&bad).is_err());
        }
        m["services"]["db"]["volumes"][1]["target"] = json!("/data");
        assert!(OciProject::parse(&m).is_err());
    }
    #[test]
    fn validate_graph_and_reject_unmodeled_api_fields() {
        let mut model = json!({"name":"demo","networks":{"default":{"name":"demo_default","ipam":{}}},"services":{"api":service('a'),"store":service('b')}});
        let edge = json!({"condition":"service_started","required":true});
        model["services"]["api"]["depends_on"] = json!({"store":edge});
        assert_eq!(OciProject::parse(&model).unwrap().jobs[0].name, "store");
        for (k, v) in [
            ("privileged", json!(true)),
            ("volumes", json!([{}])),
            ("entrypoint", json!(["sh"])),
            ("command", json!([])),
            ("restart", json!("on-failure:3")),
            ("healthcheck", json!({"test":["CMD","sh"]})),
            ("image", json!("demo:latest")),
            ("depends_on", json!({"api":edge})),
            ("depends_on", json!({"unknown":edge})),
            ("mem_limit", json!("257m")),
            ("environment", json!({"PATH":"x"})),
            ("networks", json!({"outside":null})),
        ] {
            let mut bad = model.clone();
            bad["services"]["store"][k] = v;
            assert!(OciProject::parse(&bad).is_err(), "{k}");
        }
    }
}
