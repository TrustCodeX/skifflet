//! Report requirements without acquiring resources. No lifecycle mutations.
use super::*;
use serde_json::json;
use skifflet_client::{Client, Operation};

pub fn review(project: &Project, local: bool) -> Result<Value> {
    if !local {
        return project.plan(None);
    }
    let mut client = Client::local();
    let inventory = client.call(&Operation::Images {})?;
    ensure!(inventory["outcome"] == "ok", "local inventory unavailable");
    let mut report = project.plan(Some(
        inventory["items"].as_array().context("invalid inventory")?,
    ))?;
    let model = serde_json::to_value(project)?;
    if skifflet_client::OciProject::parse(&model).is_ok() {
        let diff = client.call(&Operation::Compose {
            project: model,
            action: skifflet_client::ComposeAction::Plan {},
        })?;
        if diff["outcome"] != "ok" {
            report["execution_supported"] = json!(false);
        }
        report["reconciliation"] = diff;
    }
    Ok(report)
}

fn command_supported(repo: &str, svc: &Service) -> bool {
    if svc.entrypoint.is_some() {
        return false;
    }
    let args = svc
        .command
        .as_ref()
        .map(|v| v.iter().map(String::as_str).collect::<Vec<_>>());
    matches!(
        (repo, args.as_deref()),
        ("hello-world", None | Some(["/hello"]))
            | (
                "alpine",
                Some(
                    ["/bin/busybox", "cat", "/etc/alpine-release"]
                        | ["/bin/busybox", "id", "-u"]
                        | ["/bin/busybox", "sleep", "8"]
                )
            )
    )
}

impl Project {
    // This is a declaration graph. Never infer ownership or the existence of
    // a host object from a Compose name, even if two keys resolve to it.
    fn volume_plan(&self) -> Result<Vec<Value>> {
        let mut grouped = BTreeMap::<&str, Vec<&str>>::new();
        for key in self.volume_keys() {
            let name = self.resources["volumes"][key]["name"]
                .as_str()
                .context("missing normalized name")?;
            grouped.entry(name).or_default().push(key);
        }
        let mut rows = vec![];
        for (name, keys) in grouped {
            let mut consumers = vec![];
            let mut writers = BTreeSet::new();
            let external = keys
                .iter()
                .filter(|&&key| self.resources["volumes"][key]["external"] == true)
                .count();
            for (service, spec) in &self.services {
                if let Some(Value::Array(mounts)) = spec.resources.get("volumes") {
                    for m in mounts {
                        if m["type"] != "volume" {
                            continue;
                        }
                        let key = m["source"].as_str().context("missing source")?;
                        if !keys.contains(&key) {
                            continue;
                        }
                        let ro = m["read_only"] == true;
                        if !ro {
                            writers.insert(service);
                        }
                        consumers.push(json!({"service":service,"key":key,"target":m["target"],
                           "read_only":ro,"nocopy":m["volume"]["nocopy"]==true}));
                    }
                }
            }
            let mut warnings = vec![];
            if keys.len() > 1 {
                warnings.push("shared_effective_name");
            }
            if external > 0 && external < keys.len() {
                warnings.push("conflicting_external_declarations");
            }
            if writers.len() > 1 {
                warnings.push("multiple_declared_writers");
            }
            rows.push(
                json!({"name":name,"keys":keys,"external":external>0,"consumers":consumers,
                "writers":writers,"warnings":warnings,"ownership":"unverified"}),
            );
        }
        Ok(rows)
    }

    fn plan(&self, inventory: Option<&[Value]>) -> Result<Value> {
        let pins: Value = serde_json::from_str(include_str!("../../../engine/images.json"))?;
        let model = serde_json::to_value(self)?;
        let servers = skifflet_client::settings(&model).is_some();
        let supported = servers || model == skifflet_client::counter();
        let order = self.order()?;
        if !supported {
            if let Ok(project) = skifflet_client::OciProject::parse(&model) {
                let mut blocked = Vec::new();
                let mut services = Vec::new();
                let extended = project.extended();
                let stateful = project.stateful();
                let read_only = project.jobs.iter().all(|j| !j.writable);
                for job in project.jobs {
                    let digest = job.image.split_once('@').unwrap().1;
                    let mut blockers = vec![];
                    let local = match inventory {
                        None => "unchecked",
                        Some(images)
                            if images.iter().any(|image| {
                                image["digest"] == digest && image["platform"] == "linux/amd64"
                            }) =>
                        {
                            "verified"
                        }
                        Some(_) => {
                            blocked.push(job.name.clone());
                            blockers.push(json!({"field":format!("services.{}.image",job.name),"reason":"missing platform digest"}));
                            "missing"
                        }
                    };
                    services.push(json!({"service":job.name,"image":job.image,"expected_digest":digest,"local":local,
                        "depends_on":self.services[&job.name].depends_on,"blockers":blockers,
                        "user":job.user,"external_secret":job.secret,"named_mounts":job.mounts,"input_bind":job.bind,"output_bind":job.output,"tmpfs":job.tmpfs,"networks":job.links.networks,"publications":job.links.ports,"dependencies":job.dependencies,"volume":job.volume,"read_only":!job.writable,"health_port":job.probe.as_ref().and_then(skifflet_client::Probe::http_port),"probe":job.probe,"max_restarts":job.retries,"publish":job.options.publish,"memory_mib":job.options.memory_mib,"tasks":job.options.pids,"cpu_millis":job.options.cpu_millis}));
                }
                return Ok(
                    json!({"project":self.name,"mode":"review","execution_supported":blocked.is_empty(),
                    "inventory_checked":inventory.is_some(),"admission":"requires controller policy and port reservation",
                    "start_order":order,"shutdown_order":order.iter().rev().collect::<Vec<_>>(),"services":services,
                    "blocked_services":blocked,"volumes":self.volume_plan()?,"runtime_policy":{"requires_mount_grant":extended,"read_only":read_only,"requires_stateful_grant":stateful,"network":project.network,"max_active":6,"max_projects":2}}),
                );
            }
        }
        let mut rows = vec![];
        let mut blocked = BTreeSet::new();
        for name in &order {
            let service = &self.services[name];
            let mut diagnostics = vec![];
            let mut problem = |field: &str, reason: &str| {
                diagnostics
                    .push(json!({"field":format!("services.{name}.{field}"),"reason":reason}))
            };
            let requested = &service.image;
            let mut digest = None;
            let mut cache = "unchecked";
            if let Some((repo, pin)) =
                pins.as_object()
                    .context("invalid pin set")?
                    .iter()
                    .find(|(repo, pin)| {
                        let tag = pin["tag"].as_str().unwrap_or_default();
                        let hex = pin["manifest"].as_str().unwrap_or_default();
                        *requested == format!("{repo}:{tag}")
                            || *requested == format!("{repo}@sha256:{hex}")
                    })
            {
                let revision = format!(
                    "sha256:{}",
                    pin["manifest"].as_str().context("missing digest")?
                );
                if !supported && !command_supported(repo, service) {
                    problem(
                        "command",
                        "image defaults or command differ from the reviewed workload",
                    );
                }
                if let Some(images) = inventory {
                    cache = match images.iter().find(|i| i["image"] == *repo) {
                        None => "missing",
                        Some(i)
                            if i["digest"] != revision
                                || i["tree"] != pin["tree"]
                                || i["platform"] != "linux/amd64" =>
                        {
                            "mismatch"
                        }
                        Some(i) if !requested.contains('@') && i["tag"] != *requested => "unbound",
                        _ => "verified",
                    };
                    if cache != "verified" {
                        problem("image", cache);
                    }
                }
                digest = Some(revision);
            } else {
                problem("image", "expected a reviewed tag or qualified digest");
            }
            let res = &service.resources;
            if !supported && !res.contains_key("network_mode") {
                problem("networks", "project networking is unavailable");
            }
            if res.get("read_only") != Some(&json!(true)) {
                problem("read_only", "a writable root is unavailable");
            }
            if !res.contains_key("pull_policy") {
                problem("pull_policy", "explicit never is required");
            }
            for (key, reason) in [
                ("ports", "host publication is unavailable"),
                ("volumes", "mounts are unavailable"),
                ("healthcheck", "health probes are unavailable"),
                ("restart", "restart policy requires a reviewed server"),
                ("environment", "environment requires a reviewed server"),
            ] {
                if !supported && res.contains_key(key) {
                    problem(key, reason);
                }
            }
            for (dep, edge) in &service.depends_on {
                let path = format!("depends_on.{dep}");
                if !servers && edge.condition == "service_healthy" {
                    problem(&path, "no health evidence");
                }
                if edge.required && blocked.contains(dep) {
                    problem(&path, "required predecessor has blockers");
                }
            }
            if !diagnostics.is_empty() {
                blocked.insert(name.clone());
            }
            rows.push(
                json!({"service":name,"image":requested,"expected_digest":digest,
              "local":cache,"depends_on":service.depends_on,"blockers":diagnostics}),
            );
        }
        Ok(
            json!({"project":self.name,"mode":"review","execution_supported":supported && blocked.is_empty(),
          "volumes":self.volume_plan()?,"inventory_checked":inventory.is_some(),"blocked_services":blocked,"start_order":order,
          "shutdown_order":order.iter().rev().collect::<Vec<_>>(),"services":rows,
          "runtime_policy":{"uid":65532,"network":if servers{"servers_default"}else if supported{"counter_default"}else{"none"},"read_only":true,"memory_mib":64,"tasks":32,"max_active":2}}),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn review_volume_consumers_and_conflicting_names() {
        let input = include_str!("../../../../validation/compose/storage.yaml");
        let p = parse_named(input, Some("lab")).unwrap();
        let plan = p.plan(None).unwrap();
        let volumes = plan["volumes"].as_array().unwrap();
        let data = volumes.iter().find(|v| v["name"] == "lab_data").unwrap();
        assert_eq!(data["writers"], json!(["writer"]));
        assert_eq!(data["consumers"][0]["service"], "reader");
        assert_eq!(data["consumers"][0]["read_only"], true);
        assert_eq!(data["consumers"][1]["nocopy"], true);
        let alias = input
            .replace("shared-backup", "operator-reports")
            .replace("reports:/reports:ro", "reports:/reports");
        let rows = parse_named(&alias, None).unwrap().volume_plan().unwrap();
        let shared = rows
            .iter()
            .find(|v| v["name"] == "operator-reports")
            .unwrap();
        assert_eq!(shared["ownership"], "unverified");
        assert_eq!(
            shared["warnings"],
            json!([
                "shared_effective_name",
                "conflicting_external_declarations",
                "multiple_declared_writers"
            ])
        );
    }
    #[test]
    fn static_plan_keeps_unverified_state_explicit() {
        let p = parse_named(
            include_str!("../../../../validation/compose/compose.yaml"),
            None,
        )
        .unwrap();
        let result = p.plan(None).unwrap();
        assert_eq!(result["inventory_checked"], false);
        assert_eq!(result["execution_supported"], false);
        assert_eq!(
            result["shutdown_order"],
            json!(["release", "identity", "greeting"])
        );
        assert_eq!(result["blocked_services"], json!([]));
        let missing = p.plan(Some(&[])).unwrap();
        assert_eq!(missing["blocked_services"].as_array().unwrap().len(), 3);
        assert_eq!(
            missing["services"][1]["blockers"][1]["reason"],
            "required predecessor has blockers"
        );
    }
    #[test]
    fn missing_bindings_and_unexpected_digests_are_distinct() {
        let p = parse_named(
            include_str!("../../../../validation/compose/compose.yaml"),
            None,
        )
        .unwrap();
        let pins: Value =
            serde_json::from_str(include_str!("../../../engine/images.json")).unwrap();
        let images = [
            json!({"image":"hello-world","digest":"wrong"}),
            json!({"image":"alpine","platform":"linux/amd64","tree":pins["alpine"]["tree"],
                   "digest":format!("sha256:{}",pins["alpine"]["manifest"].as_str().unwrap())}),
        ];
        let result = p.plan(Some(&images)).unwrap();
        assert_eq!(result["services"][0]["local"], "mismatch");
        assert_eq!(result["services"][1]["local"], "unbound");
    }
    #[test]
    fn no_silent_resource_fallback() {
        let p = parse_named(
            include_str!("../../../../validation/compose/counter.yaml"),
            None,
        )
        .unwrap();
        let result = p.plan(None).unwrap();
        assert_eq!(result["start_order"], json!(["db", "web"]));
        let text = result.to_string();
        for key in [
            "db.volumes",
            "db.healthcheck",
            "db.networks",
            "web.ports",
            "web.depends_on.db",
        ] {
            assert!(text.contains(key), "{key}");
        }
    }
}
