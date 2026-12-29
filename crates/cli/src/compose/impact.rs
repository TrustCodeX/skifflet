//! Hypothetical startup impact only. Compose declarations cannot establish
//! runtime reachability or whether an existing generation still works.
use super::*;
use serde_json::json;

#[derive(Default)]
struct Paths {
    total: u64,
    required: u64,
    witness: Vec<Value>,
}

impl Project {
    pub fn impact(&self, target: &str, from: Option<&str>) -> Result<Value> {
        ensure!(
            self.services.contains_key(target),
            "unknown dependency target"
        );
        if let Some(caller) = from {
            ensure!(
                caller != target && self.services.contains_key(caller),
                "expected another project service as consumer"
            );
        }
        let mut paths = BTreeMap::<String, Paths>::new();
        let mut rows = vec![];
        // Acyclic graph with at most 32 services. Count paths without
        // enumerating them. Keep one shortest all-required witness if any.
        for name in self.order()? {
            if name == target {
                paths.insert(
                    name,
                    Paths {
                        total: 1,
                        required: 1,
                        witness: vec![],
                    },
                );
                continue;
            }
            let mut current = Paths::default();
            for (dep, edge) in &self.services[&name].depends_on {
                let parent = &paths[dep];
                if parent.total == 0 {
                    continue;
                }
                let mandatory = edge.required && parent.required > 0;
                if (current.required == 0 && mandatory)
                    || ((current.required > 0) == mandatory
                        && (current.total == 0 || parent.witness.len() + 1 < current.witness.len()))
                {
                    current.witness = vec![
                        json!({"consumer":name,"provider":dep,"condition":edge.condition,"required":edge.required}),
                    ];
                    current.witness.extend_from_slice(&parent.witness);
                }
                current.total += parent.total;
                if edge.required {
                    current.required += parent.required;
                }
            }
            if from.is_none_or(|c| c == name) {
                let state = if current.required > 0 {
                    "blocked_start"
                } else if current.total > 0 {
                    "optional_path"
                } else {
                    "no_declared_path"
                };
                rows.push(json!({"consumer":name,"startup":state,"paths":current.total,"required_paths":current.required,"witness":current.witness}));
            }
            paths.insert(name, current);
        }
        Ok(
            json!({"project":self.name,"target":target,"evidence":"compose.depends_on",
            "scenario":"target cannot start in a fresh project","runtime_impact":"unknown",
            "consumers":rows}),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn direct_and_indirect_edges_keep_their_conditions() {
        let p = parse_named(
            include_str!("../../../../validation/compose/compose.yaml"),
            None,
        )
        .unwrap();
        let report = p.impact("greeting", Some("release")).unwrap();
        let row = &report["consumers"][0];
        assert_eq!(row["startup"], "blocked_start");
        assert_eq!(row["witness"][0]["condition"], "service_started");
        assert_eq!(
            row["witness"][1]["condition"],
            "service_completed_successfully"
        );
        assert_eq!(report["runtime_impact"], "unknown");
        assert!(p.impact("missing", None).is_err());
        assert!(p.impact("release", Some("release")).is_err());
        assert!(p.impact("identity", Some("missing")).is_err());
    }

    #[test]
    fn required_chain_outranks_optional_shortcut() {
        let p = parse_named(
            r#"
name: mixed
services:
  db: {image: alpine}
  core: {image: alpine, depends_on: [db]}
  web:
    image: alpine
    depends_on:
      db: {condition: service_started, required: false}
      core: {condition: service_healthy}
  notify:
    image: alpine
    depends_on:
      web: {condition: service_started, required: false}
  other: {image: alpine}
"#,
            None,
        )
        .unwrap();
        let report = p.impact("db", None).unwrap();
        let rows = report["consumers"].as_array().unwrap();
        let row = |key: &str| rows.iter().find(|v| v["consumer"] == key).unwrap();
        assert_eq!(row("other")["startup"], "no_declared_path");
        assert_eq!(row("web")["required_paths"], 1);
        assert_eq!(row("web")["paths"], 2);
        assert_eq!(row("web")["witness"][0]["provider"], "core");
        assert_eq!(row("notify")["startup"], "optional_path");
        assert_eq!(row("notify")["paths"], 2);
        assert_eq!(row("notify")["required_paths"], 0);
    }

    #[test]
    fn bounded_witness_for_exponentially_many_paths() {
        let mut doc = String::from("name: dense\nservices:\n");
        for n in 0..32 {
            let deps = (0..n)
                .map(|i| format!("s{i}"))
                .collect::<Vec<_>>()
                .join(", ");
            doc.push_str(&format!(
                "  s{n}: {{image: alpine, depends_on: [{deps}]}}\n"
            ));
        }
        let report = parse_named(&doc, None)
            .unwrap()
            .impact("s0", Some("s31"))
            .unwrap();
        assert_eq!(report["consumers"][0]["required_paths"], 1u64 << 30);
        assert_eq!(
            report["consumers"][0]["witness"].as_array().unwrap().len(),
            1
        );
    }
}
