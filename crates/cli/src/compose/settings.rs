//! Explicit public settings only. Resolve after parsing YAML.
use super::*;

fn assignments(text: &str) -> Result<BTreeMap<&str, &str>> {
    ensure!(text.len() <= 4096, "settings exceed 4 KiB");
    let mut vars = BTreeMap::new();
    for line in text
        .lines()
        .filter(|l| !l.is_empty() && !l.starts_with('#'))
    {
        let (name, value) = line.split_once('=').context("expected NAME=value")?;
        ensure!(
            matches!(name, "SITE_NAME" | "REPORT" | "LANG" | "CACHE_LIMIT")
                && (1..=32).contains(&value.len())
                && value
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
                && vars.insert(name, value).is_none(),
            "invalid or repeated public setting"
        );
    }
    Ok(vars)
}

pub(super) fn resolve(doc: &mut Value, text: &str) -> Result<()> {
    let vars = assignments(text)?;
    if let Some(services) = doc.get_mut("services").and_then(Value::as_object_mut) {
        for service in services.values_mut() {
            if let Some(env) = service
                .get_mut("environment")
                .and_then(Value::as_object_mut)
            {
                for value in env.values_mut() {
                    if let Some(name) = value
                        .as_str()
                        .and_then(|s| s.strip_prefix("${"))
                        .and_then(|s| s.strip_suffix('}'))
                    {
                        *value = Value::from(*vars.get(name).context("missing public setting")?);
                    }
                }
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn explicit_values_only() {
        let mut doc = serde_json::json!({"services":{"api":{"environment":{"SITE_NAME":"${SITE_NAME}"},"command":["${SITE_NAME}"]}}});
        assert!(resolve(&mut doc, "").is_err());
        resolve(&mut doc, "# project\nSITE_NAME=ledger-1\n").unwrap();
        assert_eq!(
            doc["services"]["api"]["environment"]["SITE_NAME"],
            "ledger-1"
        );
        assert_eq!(doc["services"]["api"]["command"][0], "${SITE_NAME}");
        for text in [
            "PASSWORD=hidden",
            "SITE_NAME=a\nSITE_NAME=b",
            "SITE_NAME=${LANG}",
            "LANG=$(id)",
            "LANG=",
            "export LANG=a",
        ] {
            assert!(assignments(text).is_err());
        }
    }
}
#[cfg(test)]
mod billing {
    use super::*;
    const INPUT: &str = include_str!("../../../../validation/v0150/compose.yaml");
    const SETTINGS: &str = include_str!("../../../../validation/v0150/public.env");

    fn model(text: &str) -> Result<Value> {
        Ok(serde_json::to_value(parse_settings(text, None, SETTINGS)?)?)
    }

    #[test]
    fn credentials_and_checks_are_role_bound() {
        assert!(parse_settings(INPUT, None, "").is_err());
        let plan = model(INPUT).unwrap();
        let project = skifflet_client::OciProject::parse(&plan).unwrap();
        assert_eq!(project.jobs[0].uid, 70);
        assert!(project.jobs[1].wait_healthy);
        assert_eq!(project.jobs[1].options.env, ["SITE_NAME=ledger-demo"]);
        for (old, new) in [
            ("65532:65532", "0:0"),
            ("70:70", "70:71"),
            ("70:70", "postgres"),
            ("secrets: [pgpass]", "secrets: [password]"),
            ("external: true", "file: /tmp/key"),
            ("service_healthy", "service_started"),
            ("exec /skifflet-app", "cat /run/secrets/pgpass"),
            ("pg_isready", "psql"),
            ("CMD", "CMD-SHELL"),
            ("timeout: 1s", "timeout: 9s"),
        ] {
            assert!(INPUT.contains(old));
            assert!(
                model(&INPUT.replace(old, new))
                    .and_then(|m| skifflet_client::OciProject::parse(&m))
                    .is_err(),
                "{old}"
            );
        }
    }
}
