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
pub fn output_bind() -> Value {
    json!({"type":"bind","source":"/srv/skifflet-v0160/output","target":"/export","read_only":false,"bind":{"create_host_path":false}})
}
pub fn scratch_mount() -> Value {
    json!({"type":"tmpfs","target":"/scratch","tmpfs":{"size":1048576}})
}
pub fn volume_target(path: &str) -> bool {
    path.strip_prefix('/').is_some_and(|label| {
        key(label)
            && !matches!(
                label,
                "proc"
                    | "dev"
                    | "sys"
                    | "run"
                    | "etc"
                    | "bin"
                    | "boot"
                    | "root"
                    | "lib"
                    | "usr"
                    | "tmp"
                    | "var"
                    | "sbin"
                    | "input"
                    | "state"
                    | "work"
                    | "scratch"
                    | "export"
                    | "skifflet-init"
            )
    })
}
pub fn compose_bind() -> Value {
    json!({"type":"bind","source":"/srv/skifflet-v0160/input","target":"/input","read_only":true,"bind":{"create_host_path":false}})
}
#[derive(serde::Serialize, Deserialize, Debug, Clone, PartialEq)]
pub struct Probe {
    pub args: Vec<String>,
    pub interval: u8,
    pub timeout: u8,
    pub grace: u8,
    pub retries: u8,
}
impl Probe {
    pub fn parse(h: &Value) -> Result<Option<Self>> {
        if h == &json!({"disable":true}) {
            return Ok(None);
        }
        let map = h.as_object().context("expected healthcheck object")?;
        ensure!(
            map.keys().all(|k| matches!(
                k.as_str(),
                "test" | "interval" | "timeout" | "retries" | "start_period"
            )),
            "unsupported check option"
        );
        let timing = |key: &str, default: u8, min: u8, max: u8| -> Result<u8> {
            let Some(raw) = map.get(key) else {
                return Ok(default);
            };
            let n = raw
                .as_str()
                .and_then(|s| s.strip_suffix('s'))
                .and_then(|s| s.parse::<u8>().ok())
                .context("expected whole seconds")?;
            ensure!((min..=max).contains(&n), "check timing outside bounds");
            Ok(n)
        };
        let test: Vec<String> = serde_json::from_value(h["test"].clone())?;
        ensure!(
            (2..=17).contains(&test.len())
                && test[0] == "CMD"
                && test[1].starts_with('/')
                && !test[1].contains("..")
                && test.iter().all(|a| !a.is_empty()
                    && a.len() <= 128
                    && !a.contains('$')
                    && !a.chars().any(char::is_control)),
            "expected literal executable CMD"
        );
        let retries = map
            .get("retries")
            .map_or(Some(2), Value::as_u64)
            .context("check retries")?;
        ensure!((1..=5).contains(&retries));
        let p = Self {
            args: test[1..].to_vec(),
            interval: timing("interval", 1, 1, 5)?,
            timeout: timing("timeout", 1, 1, 3)?,
            grace: timing("start_period", 0, 0, 10)?,
            retries: retries as u8,
        };
        if p.args[0] == "/skifflet-init" {
            ensure!(p.http_port().is_some(), "invalid HTTP check")
        }
        Ok(Some(p))
    }
    pub fn http_port(&self) -> Option<u16> {
        if self.args.len() != 3 || self.args[0] != "/skifflet-init" || self.args[1] != "probe-http"
        {
            return None;
        }
        self.args[2].parse().ok().filter(|p| *p >= 1024)
    }
}
pub fn account(s: &str) -> bool {
    let part = |v: &str| {
        v.parse::<u32>().map_or_else(
            |_| key(v) && v.as_bytes()[0].is_ascii_lowercase(),
            |n| (1..=65532).contains(&n) && v == n.to_string(),
        )
    };
    s.split_once(':')
        .map_or_else(|| part(s), |(a, b)| part(a) && part(b))
}
#[derive(Clone, Debug, PartialEq, Deserialize, serde::Serialize)]
pub struct Links {
    pub networks: BTreeMap<u8, Vec<String>>,
    pub ports: BTreeMap<u16, u16>,
}
/// The path is a declaration, never an instruction to open a client path.
/// Only the first operator version has a portable file representation.
pub fn file_secret(name: &str, spec: &Value) -> bool {
    !name.is_empty()
        && name.len() <= 63
        && name
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"_-".contains(&c))
        && spec == &json!({"file":format!("/run/skifflet-v0210-credentials/{name}-one/{name}")})
}

pub struct Job {
    pub file_secret: bool,
    pub links: Links,
    pub secret: Option<String>,
    pub mounts: BTreeMap<String, String>,
    pub bind: bool,
    pub output: bool,
    pub tmpfs: bool,
    pub nocopy: std::collections::BTreeSet<String>,
    pub readonly: std::collections::BTreeSet<String>,
    pub uid: u32,
    pub user: Option<String>,
    pub entrypoint: Option<Vec<String>>,
    pub clear_command: bool,
    pub shell_entry: bool,
    pub name: String,
    pub image: String,
    pub command: Vec<String>,
    pub options: Launch,
    pub volume: Option<String>,
    pub writable: bool,
    pub probe: Option<Probe>,
    pub inherit_probe: bool,
    pub dependencies: BTreeMap<String, String>,
    pub retries: u8,
}
pub struct OciProject {
    pub name: String,
    pub network: String,
    pub jobs: Vec<Job>,
}

pub fn key(s: &str) -> bool {
    (1..=63).contains(&s.len())
        && s.as_bytes()[0].is_ascii_alphanumeric()
        && s.bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"_-".contains(&b))
}

impl OciProject {
    pub fn extended(&self) -> bool {
        self.jobs.iter().any(|j| {
            j.bind || j.output || j.tmpfs || !j.mounts.is_empty() || j.shell_entry || j.writable
        }) || self.jobs.len() == 2 && self.jobs[0].image == self.jobs[1].image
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
            key(&name) && (1..=6).contains(&services.len()),
            "expected a named project with one to six services"
        );
        ensure!(
            (1..=2).contains(&networks.len()),
            "expected one or two networks"
        );
        for (net, decl) in &networks {
            let label = format!("{name}_{net}");
            ensure!(
                key(net)
                    && (*decl == json!({"name":label,"ipam":{}})
                        && net == "default"
                        && networks.len() == 1
                        || *decl
                            == json!({"name":label,"ipam":{},"driver":"bridge","internal":true})),
                "expected isolated project networks"
            );
        }
        let network = networks
            .keys()
            .map(|n| format!("{name}_{n}"))
            .collect::<Vec<_>>()
            .join(",");
        let mut jobs = vec![];
        let mut published = std::collections::BTreeSet::new();
        let mut labels = std::collections::BTreeMap::<String, String>::new();
        let mut used = std::collections::BTreeSet::new();
        ensure!(volumes.len() <= 2, "at most two volumes");
        let mut bound = false;
        let mut writer = false;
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
            let mut dependencies = BTreeMap::new();
            for (provider, edge) in s.depends_on {
                if edge == json!({"condition":"service_healthy","required":true}) {
                    ensure!(
                        jobs.iter()
                            .any(|j| j.name == provider && (j.probe.is_some() || j.inherit_probe)),
                        "service_healthy requires a monitored provider"
                    );
                } else {
                    ensure!(
                        edge == json!({"condition":"service_started","required":true})
                            || edge
                                == json!({"condition":"service_completed_successfully","required":true}),
                        "unsupported dependency"
                    );
                }
                dependencies.insert(provider, edge["condition"].as_str().unwrap().to_owned());
            }
            let mut links = Links {
                networks: BTreeMap::new(),
                ports: BTreeMap::new(),
            };
            let attached = s
                .networks
                .as_object()
                .context("expected network membership")?;
            ensure!(!attached.is_empty(), "missing network membership");
            for (net, settings) in attached {
                let slot = networks
                    .keys()
                    .position(|n| n == net)
                    .context("undeclared network")? as u8;
                used.insert(slot);
                let mut names = vec![id.clone()];
                if !settings.is_null() {
                    let aliases: Vec<String> = serde_json::from_value(settings["aliases"].clone())?;
                    ensure!(
                        (1..=4).contains(&aliases.len()) && *settings == json!({"aliases":aliases}),
                        "invalid aliases"
                    );
                    names.extend(aliases);
                }
                let mut local = std::collections::BTreeSet::new();
                for label in &names {
                    ensure!(
                        key(label)
                            && label.as_bytes()[0].is_ascii_lowercase()
                            && !label.contains('_')
                            && !label.ends_with('-')
                            && label != "localhost"
                            && local.insert(label)
                            && labels
                                .insert(label.clone(), id.clone())
                                .is_none_or(|prev| prev == id),
                        "invalid or ambiguous DNS alias"
                    );
                }
                links.networks.insert(slot, names);
            }
            ensure!(s.pull_policy == "never", "require pull_policy never");
            let retries = match s.restart.as_deref() {
                None | Some("no") => 0,
                Some("on-failure:1") => 1,
                Some("on-failure:2") => 2,
                _ => anyhow::bail!("unsupported restart budget"),
            };
            let probe = s
                .healthcheck
                .as_ref()
                .map(Probe::parse)
                .transpose()?
                .flatten();
            ensure!(
                s.user.as_deref().is_none_or(account),
                "unsupported identity"
            );
            let uid = s
                .user
                .as_deref()
                .and_then(|v| v.split(':').next()?.parse().ok())
                .unwrap_or(0);
            ensure!(
                s.entrypoint.as_ref().is_none_or(|a| a.len() <= 32
                    && a.first().is_none_or(|s| s.starts_with('/'))
                    && a.iter().all(|s| !s.is_empty()
                        && s.len() <= 256
                        && !s.contains('$')
                        && !s.chars().any(char::is_control))),
                "invalid entrypoint"
            );
            let shell_entry = s.entrypoint.is_some() || s.user.is_some() || s.secrets.is_some();
            let mut mounts = BTreeMap::new();
            let (mut output, mut tmpfs) = (false, false);
            let mut nocopy = std::collections::BTreeSet::new();
            let mut readonly = std::collections::BTreeSet::new();
            let mut bind = false;
            for m in &s.volumes {
                if *m == output_bind() {
                    ensure!(!writer, "output bind already reserved");
                    writer = true;
                    output = true;
                    continue;
                }
                if *m == scratch_mount() {
                    ensure!(!tmpfs, "duplicate tmpfs");
                    tmpfs = true;
                    continue;
                }
                if *m == compose_bind() {
                    ensure!(!bound, "duplicate input bind");
                    bound = true;
                    bind = true;
                    continue;
                }
                let target = m["target"].as_str().context("expected mount target")?;
                let source = m["source"].as_str().context("missing volume")?;
                let label = format!("{name}_{source}");
                let mut normalized = m.clone();
                if normalized["read_only"] == true {
                    readonly.insert(target.to_string());
                    normalized.as_object_mut().unwrap().remove("read_only");
                }
                if normalized["volume"] == json!({"nocopy":true}) {
                    nocopy.insert(target.to_string());
                    normalized["volume"] = json!({});
                }
                ensure!(
                    volume_target(target)
                        && key(source)
                        && key(&label)
                        && (normalized == json!({"type":"volume","source":source,"target":target})
                            || normalized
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
                let target = port["target"]
                    .as_u64()
                    .filter(|t| (u64::from(crate::Launch::PORT_MIN)..=65535).contains(t))
                    .context("invalid TCP target")? as u16;
                let host: u16 = port["published"]
                    .as_str()
                    .context("expected explicit host port")?
                    .parse()?;
                ensure!(
                    (1024..=65535).contains(&host)
                        && published.len() < 6
                        && published.insert(host)
                        && port
                            == json!({"host_ip":"127.0.0.1","published":host.to_string(),"target":target,"mode":"ingress","protocol":"tcp"}),
                    "expected unique unprivileged loopback TCP mapping"
                );
                links.ports.insert(host, target);
                if host == 18080 {
                    options.publish = Some(format!("127.0.0.1:18080:{target}"));
                }
            }
            options.validate()?;
            ensure!(
                s.command.as_ref().is_none_or(|cmd| cmd.len() <= 32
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
                file_secret: secret.as_ref().is_some_and(|s| {
                    secrets
                        .as_ref()
                        .and_then(|m| m.get(s))
                        .is_some_and(|v| file_secret(s, v))
                }),
                links,
                secret,
                name: id,
                image: s.image,
                user: s.user,
                clear_command: s.command.as_ref().is_some_and(Vec::is_empty),
                entrypoint: s.entrypoint,
                command: s.command.unwrap_or_default(),
                options,
                volume,
                mounts,
                uid,
                shell_entry,
                bind,
                output,
                tmpfs,
                nocopy,
                readonly,
                writable: !s.read_only,
                probe,
                inherit_probe: s.healthcheck.is_none(),
                dependencies,
                retries,
            });
        }
        ensure!(used.len() == networks.len(), "unused network");
        let mut expected = serde_json::Map::new();
        for j in &jobs {
            if let Some(s) = &j.secret {
                ensure!(
                    key(s)
                        && expected
                            .insert(
                                s.clone(),
                                if j.file_secret {
                                    secrets.as_ref().context("missing file")?[s].clone()
                                } else {
                                    json!({"external":true})
                                }
                            )
                            .is_none(),
                    "ambiguous secret grant"
                );
            }
        }
        ensure!(
            secrets.unwrap_or_else(|| json!({})) == Value::Object(expected),
            "expected distinct operator secret references"
        );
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
    fn reject_ambiguous_routes_and_overbroad_publication() {
        let mut model = json!({"name":"demo","networks":{"default":{"name":"demo_default","ipam":{}}},"services":{"api":service('a'),"store":service('b')}});
        let port = json!({"target":8080,"host_ip":"127.0.0.1","published":"18081","protocol":"tcp","mode":"ingress"});
        model["services"]["api"]["ports"] = json!([port]);
        assert!(OciProject::parse(&model).is_ok());
        for (key, value) in [
            ("protocol", "udp"),
            ("host_ip", "0.0.0.0"),
            ("published", "80"),
            ("published", "18080-18090"),
        ] {
            let mut bad = model.clone();
            bad["services"]["api"]["ports"][0][key] = json!(value);
            assert!(OciProject::parse(&bad).is_err());
        }
        model["services"]["store"]["ports"] = json!([port]);
        assert!(OciProject::parse(&model).is_err());
        model["services"]["store"]["ports"] = json!([]);
        model["services"]["api"]["networks"]["default"] = json!({"aliases":["store"]});
        assert!(OciProject::parse(&model).is_err());
    }
    #[test]
    fn restrict_file_sources_even_for_direct_clients() {
        let mut model = json!({"name":"demo","networks":{"default":{"name":"demo_default","ipam":{}}},"services":{"api":service('a')},"secrets":{"token":{"file":"/run/skifflet-v0210-credentials/token-one/token"}}});
        model["services"]["api"]["secrets"] = json!(["token"]);
        assert!(OciProject::parse(&model).unwrap().jobs[0].file_secret);
        for source in [
            "/etc/passwd",
            "../token",
            "/run/skifflet-v0210-credentials/token-two/token",
            "/run/skifflet-v0210-credentials/token-one/other",
        ] {
            model["secrets"]["token"]["file"] = json!(source);
            assert!(OciProject::parse(&model).is_err());
        }
        model["secrets"]["token"] = json!({"external":true});
        assert!(!OciProject::parse(&model).unwrap().jobs[0].file_secret);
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
        assert!(
            m.stateful()
                && m.jobs[1].writable
                && m.jobs[1].dependencies["store"] == "service_healthy"
        );
        assert_eq!(m.jobs[0].volume.as_deref(), Some("demo_db"));
        assert_eq!(m.jobs[1].retries, 2);
        for (path, bad) in [
            ("/volumes/db/name", json!("other_db")),
            ("/services/store/healthcheck", json!({"disable":true})),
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
            ("command", json!(["bad$arg"])),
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
