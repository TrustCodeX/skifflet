//! Validate the normalized OCI Compose subset independently of YAML or host state.
use crate::Launch;
use anyhow::{ensure, Context, Result};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Model {
    name: String,
    services: BTreeMap<String, Service>,
    networks: BTreeMap<String, Value>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Service {
    image: String,
    command: Option<Vec<String>>,
    entrypoint: Option<Vec<String>>,
    pull_policy: String,
    read_only: bool,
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
}
pub struct Job {
    pub name: String,
    pub image: String,
    pub command: Vec<String>,
    pub options: Launch,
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
    pub fn parse(value: &Value) -> Result<Self> {
        let Model {
            name,
            mut services,
            networks,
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
        let mut images = BTreeSet::new();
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
            ensure!(
                s.depends_on
                    .values()
                    .all(|v| *v == json!({"condition":"service_started","required":true})),
                "expected required service_started dependency"
            );
            ensure!(
                s.networks == json!({(net.clone()):null}),
                "service must join the project network"
            );
            ensure!(
                s.pull_policy == "never"
                    && s.read_only
                    && s.entrypoint.is_none()
                    && s.restart.as_deref().is_none_or(|r| r == "no"),
                "require pull_policy never, read_only true, image entrypoint and no restarts"
            );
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
                        .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
                    && images.insert(hash.to_owned()),
                "expected distinct digest-pinned images"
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
            jobs.push(Job {
                name: id,
                image: s.image,
                command: s.command.unwrap_or_default(),
                options,
            });
        }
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
    fn validate_graph_and_reject_unmodeled_api_fields() {
        let mut model = json!({"name":"demo","networks":{"default":{"name":"demo_default","ipam":{}}},"services":{"api":service('a'),"store":service('b')}});
        let edge = json!({"condition":"service_started","required":true});
        model["services"]["api"]["depends_on"] = json!({"store":edge});
        assert_eq!(OciProject::parse(&model).unwrap().jobs[0].name, "store");
        for (k, v) in [
            ("privileged", json!(true)),
            ("volumes", json!([])),
            ("entrypoint", json!(["sh"])),
            ("command", json!([])),
            ("read_only", json!(false)),
            ("image", service('a')["image"].clone()),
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
