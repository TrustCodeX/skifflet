//! File-only normalization. Lifecycle operations use the local controller.
mod impact;
pub mod lifecycle;
pub mod plan;
mod resources;
mod settings;
use anyhow::{bail, ensure, Context, Result};
use serde::Serialize;
use serde_json::{Map, Value};
use serde_saphyr::{Budget, DuplicateKeyPolicy, MergeKeyPolicy, Options};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs::OpenOptions,
    io::Read,
    os::unix::fs::OpenOptionsExt,
};

const MAX_BYTES: u64 = 65536;
#[derive(Serialize)]
pub struct Project {
    pub name: String,
    pub services: BTreeMap<String, Service>,
    #[serde(flatten)]
    pub resources: Map<String, Value>,
}
#[derive(Serialize)]
pub struct Service {
    pub image: String,
    pub command: Option<Vec<String>>,
    pub entrypoint: Option<Vec<String>>,
    #[serde(flatten)]
    pub resources: Map<String, Value>,
    #[serde(skip_serializing_if = "BTreeMap::is_empty")]
    pub depends_on: BTreeMap<String, Dependency>,
}
#[derive(Serialize)]
pub struct Dependency {
    pub condition: String,
    pub required: bool,
}

fn name_ok(name: &str) -> bool {
    (1..=63).contains(&name.len())
        && name.as_bytes()[0].is_ascii_alphanumeric()
        && name
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"_-".contains(&b))
}

fn fields<'a>(v: &'a Value, allowed: &[&str], path: &str) -> Result<&'a Map<String, Value>> {
    let map = v
        .as_object()
        .with_context(|| format!("{path} must be a mapping"))?;
    for k in map.keys() {
        if !allowed.contains(&k.as_str()) {
            let field = if name_ok(k) { k.as_str() } else { "<unknown>" };
            bail!("{path}.{field} is unsupported in the offline profile")
        }
    }
    Ok(map)
}

fn dependencies(value: Option<&Value>, path: &str) -> Result<BTreeMap<String, Dependency>> {
    let mut deps = BTreeMap::new();
    let mut add = |name: &str, condition: &str, required: bool| -> Result<()> {
        ensure!(
            name_ok(name) && !deps.contains_key(name),
            "{path} has an invalid or repeated dependency"
        );
        ensure!(
            matches!(
                condition,
                "service_started" | "service_healthy" | "service_completed_successfully"
            ),
            "{path}.{name}.condition is unsupported"
        );
        deps.insert(
            name.to_owned(),
            Dependency {
                condition: condition.to_owned(),
                required,
            },
        );
        Ok(())
    };
    match value {
        None => {}
        Some(Value::Array(list)) => {
            for name in list {
                add(
                    name.as_str().context("expected a dependency name")?,
                    "service_started",
                    true,
                )?;
            }
        }
        Some(Value::Object(map)) => {
            for (name, dep) in map {
                let dep = fields(dep, &["condition", "required"], path)?;
                let condition = dep
                    .get("condition")
                    .and_then(Value::as_str)
                    .context("missing dependency condition")?;
                let required = dep
                    .get("required")
                    .map(|v| v.as_bool().context("required must be boolean"))
                    .transpose()?
                    .unwrap_or(true);
                add(name, condition, required)?;
            }
        }
        _ => bail!("{path} must be an array or mapping"),
    }
    Ok(deps)
}

fn service(name: &str, v: &Value) -> Result<Service> {
    let path = format!("services.{name}");
    let map = fields(
        v,
        &[
            "image",
            "network_mode",
            "networks",
            "mem_limit",
            "cpus",
            "pids_limit",
            "pull_policy",
            "read_only",
            "user",
            "entrypoint",
            "command",
            "depends_on",
            "ports",
            "volumes",
            "secrets",
            "healthcheck",
            "environment",
            "restart",
        ],
        &path,
    )?;
    let image = v["image"]
        .as_str()
        .with_context(|| format!("{path}.image is required"))?;
    ensure!(
        (1..=180).contains(&image.len())
            && image
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"./:_-@".contains(&b)),
        "{path}.image requires a literal reference"
    );
    let list = |key: &str| -> Result<Option<Vec<String>>> {
        if v[key].is_null() {
            return Ok(None);
        }
        let args = v[key]
            .as_array()
            .with_context(|| format!("{path}.{key} must be an argument list"))?;
        ensure!(args.len() <= 32, "{path}.{key} is too long");
        let mut out = vec![];
        for arg in args {
            let a = arg
                .as_str()
                .with_context(|| format!("{path}.{key} expects strings"))?;
            ensure!(
                a.len() <= 256 && !a.contains('$') && !a.chars().any(char::is_control),
                "{path}.{key} requires literal arguments"
            );
            out.push(a.to_owned());
        }
        Ok(Some(out))
    };
    Ok(Service {
        image: image.to_owned(),
        command: list("command")?,
        entrypoint: list("entrypoint")?,
        resources: resources::service_fields(v)
            .with_context(|| format!("{path} resource configuration"))?,
        depends_on: dependencies(map.get("depends_on"), &format!("{path}.depends_on"))?,
    })
}

impl Project {
    pub fn volume_keys(&self) -> Vec<&str> {
        self.resources
            .get("volumes")
            .and_then(Value::as_object)
            .into_iter()
            .flat_map(|m| m.keys().map(String::as_str))
            .collect()
    }

    pub fn order(&self) -> Result<Vec<String>> {
        let mut done = BTreeSet::new();
        let mut order = vec![];
        for (name, svc) in &self.services {
            for dep in svc.depends_on.keys() {
                ensure!(
                    self.services.contains_key(dep),
                    "services.{name}.depends_on.{dep} has no matching service"
                );
            }
        }
        while order.len() < self.services.len() {
            let (name, _) = self
                .services
                .iter()
                .find(|(name, svc)| {
                    !done.contains(*name) && svc.depends_on.keys().all(|dep| done.contains(dep))
                })
                .context("dependency cycle in services")?;
            done.insert(name);
            order.push(name.clone());
        }
        Ok(order)
    }
}

#[cfg(test)]
fn parse_named(text: &str, project_name: Option<&str>) -> Result<Project> {
    parse_settings(text, project_name, "")
}

#[cfg(test)]
fn parse_settings(text: &str, project_name: Option<&str>, settings: &str) -> Result<Project> {
    parse_at(text, project_name, settings, None)
}
fn parse_at(
    text: &str,
    project_name: Option<&str>,
    settings: &str,
    root: Option<&std::path::Path>,
) -> Result<Project> {
    ensure!(
        text.len() <= MAX_BYTES as usize,
        "Compose input exceeds 64 KiB"
    );
    let mut budget = Budget::default();
    budget.max_events = 4096;
    budget.max_depth = 16;
    budget.flow_nesting_limit = 16;
    budget.max_aliases = 0;
    budget.max_anchors = 0;
    let mut options = Options::default();
    options.budget = Some(budget);
    options.duplicate_keys = DuplicateKeyPolicy::Error;
    options.merge_keys = MergeKeyPolicy::Error;
    options.reject_unsupported_tags = true;
    options.with_snippet = false;
    let mut doc: Value = serde_saphyr::from_str_with_options(text, options)
        .map_err(|_| anyhow::anyhow!("invalid or unsupported Compose YAML"))?;
    settings::resolve(&mut doc, settings, root)?;
    fields(
        &doc,
        &["name", "services", "volumes", "networks", "secrets"],
        "project",
    )?;
    let name = project_name
        .or_else(|| doc["name"].as_str())
        .filter(|s| name_ok(s))
        .context("explicit lowercase project name required")?;
    let source = doc["services"]
        .as_object()
        .context("services must be a mapping")?;
    ensure!(
        (1..=32).contains(&source.len()),
        "expected 1 to 32 services"
    );
    let mut services = BTreeMap::new();
    for (key, v) in source {
        ensure!(name_ok(key), "invalid service name");
        services.insert(key.clone(), service(key, v)?);
    }
    let project = Project {
        name: name.to_owned(),
        resources: resources::project_fields(name, &services, &doc)?,
        services,
    };
    project.order()?;
    Ok(project)
}

fn read_file(path: &str, limit: u64) -> Result<String> {
    let file = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)?;
    ensure!(
        file.metadata()?.is_file(),
        "expected a regular Compose file"
    );
    let mut text = String::new();
    file.take(limit + 1).read_to_string(&mut text)?;
    Ok(text)
}
pub fn load(path: &str, project_name: Option<&str>, settings: Option<&str>) -> Result<Project> {
    let text = read_file(path, MAX_BYTES)?;
    let public = settings
        .map(|s| read_file(s, 4096))
        .transpose()?
        .unwrap_or_default();
    let root = std::path::Path::new(path)
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or_else(|| std::path::Path::new("."));
    parse_at(&text, project_name, &public, Some(root))
        .with_context(|| format!("Compose file {path:?}"))
}

#[cfg(test)]
mod tests {
    use super::*;
    fn parse(input: &str) -> Result<Project> {
        parse_named(input, None)
    }
    const COUNTER: &str = include_str!("../../../validation/compose/counter.yaml");
    #[test]
    fn hosted_site_normalizes_to_the_reviewed_model() {
        let project = parse(include_str!("../../../validation/hosted-site/site.yaml")).unwrap();
        let expected: Value = serde_json::from_str(include_str!(
            "../../../validation/hosted-site/normalized.json"
        ))
        .unwrap();
        assert_eq!(serde_json::to_value(project).unwrap(), expected);
    }
    #[test]
    fn matches_long_and_short_resource_forms() {
        let actual = parse(include_str!(
            "../../../validation/compose/declarations.yaml"
        ))
        .unwrap();
        let expected: Value = serde_json::from_str(include_str!(
            "../../../validation/compose/declarations.json"
        ))
        .unwrap();
        assert_eq!(serde_json::to_value(actual).unwrap(), expected);
    }
    #[test]
    fn matches_acceptance_project_and_override() {
        for (name, reference) in [
            (
                None,
                include_str!("../../../validation/compose/counter.json"),
            ),
            (
                Some("counter2"),
                include_str!("../../../validation/compose/counter2.json"),
            ),
        ] {
            let actual = serde_json::to_value(parse_named(COUNTER, name).unwrap()).unwrap();
            assert_eq!(actual, serde_json::from_str::<Value>(reference).unwrap());
        }
    }
    #[test]
    fn reject_unsafe_or_unsupported_declarations() {
        for bad in [
            COUNTER.replace("data:/", "missing:/"),
            COUNTER.replace("data:/", "./local:/"),
            COUNTER.replace("18080", "65536"),
            COUNTER.replace("8080\"", "8080/sctp\""),
            COUNTER.replace("CMD", "CMD-SHELL"),
            COUNTER.replace("data: {}", "data: {external: true, driver: local}"),
        ] {
            assert!(parse(&bad).is_err());
        }
    }
    const STORAGE: &str = include_str!("../../../validation/compose/storage.yaml");
    #[test]
    fn storage_names_and_mount_options() {
        for (name, reference) in [
            (
                None,
                include_str!("../../../validation/compose/storage.json"),
            ),
            (
                Some("lab"),
                include_str!("../../../validation/compose/storage-lab.json"),
            ),
        ] {
            let project = parse_named(STORAGE, name).unwrap();
            assert_eq!(
                project.volume_keys(),
                ["archive", "backup", "data", "reports"]
            );
            assert_eq!(
                serde_json::to_value(project).unwrap(),
                serde_json::from_str::<Value>(reference).unwrap()
            );
        }
        assert!(parse(SAMPLE).unwrap().volume_keys().is_empty());
    }
    #[test]
    fn refuse_unrepresentable_storage_options() {
        for bad in [
            STORAGE.replace("ro,nocopy", "rw,ro"),
            STORAGE.replace("ro,nocopy", "nocopy,nocopy"),
            STORAGE.replace("nocopy: true", "nocopy: 1"),
            STORAGE.replace("driver: local", "driver: custom"),
            STORAGE.replace("driver: local", "driver_opts: {type: tmpfs}"),
            STORAGE.replace("operator-reports", "../outside"),
            STORAGE.replace("external: true", "external: yes-please"),
            STORAGE.replace("nocopy: true", "subpath: ../"),
        ] {
            assert!(parse(&bad).is_err());
        }
    }
    const SAMPLE: &str = include_str!("../../../validation/compose/compose.yaml");
    #[test]
    fn matches_compose_reference() {
        let project = parse(SAMPLE).unwrap();
        let expected: Value =
            serde_json::from_str(include_str!("../../../validation/compose/expected.json"))
                .unwrap();
        assert_eq!(serde_json::to_value(&project).unwrap(), expected);
        assert_eq!(
            project.order().unwrap(),
            ["greeting", "identity", "release"]
        );
    }
    #[test]
    fn reject_invalid_projects_without_side_effects() {
        for text in [
            SAMPLE.replace("depends_on: [identity]", "depends_on: [missing]"),
            SAMPLE.replace("depends_on: [identity]", "depends_on: [identity, identity]"),
            SAMPLE.replace(
                "greeting:\n    image",
                "greeting:\n    depends_on: [release]\n    image",
            ),
            SAMPLE.replace("service_completed_successfully", "unknown"),
            SAMPLE.replace("alpine:3.23", "${IMAGE}"),
            SAMPLE.replace("read_only: true", "read_only: invalid"),
            SAMPLE.replace("read_only: true", "read_only: true\n    read_only: true"),
            SAMPLE.replace("image: alpine:3.23", "image: !include test.yaml"),
            SAMPLE.replace("    network_mode: none", "    network_mode: host"),
            SAMPLE.replace("    pull_policy: never", "    pull_policy: always"),
            SAMPLE.replace("greeting:\n    image", "greeting: &anchor\n    image"),
            format!("{SAMPLE}\n---\nname: ignored"),
            "x".repeat(65537),
        ] {
            assert!(parse(&text).is_err(), "unexpectedly accepted {text:.130}");
        }
    }
    #[test]
    fn reject_unsupported_fields_without_echoing_values() {
        let bad = SAMPLE.replace(
            "    image: hello-world:latest",
            "    environment: {PASSWORD: sensitive-value}\n    image: hello-world:latest",
        );
        let err = parse(&bad).err().unwrap().to_string();
        assert!(err.contains("services.greeting.environment"));
        assert!(!err.contains("sensitive-value"));
    }
}
