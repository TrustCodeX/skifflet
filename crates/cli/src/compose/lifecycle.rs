//! Bounded local project operations. The CLI never starts processes directly.
use super::*;
use skifflet_client::{Client, ComposeAction, Operation};
use std::{
    thread,
    time::{Duration, Instant},
};

fn request(args: &[&str]) -> Result<String> {
    match args {
        [] => Ok(std::fs::read_to_string("/proc/sys/kernel/random/uuid")?
            .trim()
            .to_owned()),
        ["--request", key] => Ok(key.to_string()),
        _ => bail!("expected an optional --request KEY"),
    }
}
pub fn execute(model: Project, cmd: &[&str], json: bool) -> Result<()> {
    let action = match cmd {
        ["up", "--expect", generation, revision, args @ ..]
        | ["up", "-d" | "--detach", "--expect", generation, revision, args @ ..] => {
            ComposeAction::Apply {
                request: request(args)?,
                generation: generation.to_string(),
                revision: revision.to_string(),
            }
        }
        ["stop", args @ ..] => ComposeAction::Stop {
            request: request(args)?,
        },
        ["restart", name, args @ ..] if model.services.contains_key(*name) => {
            ComposeAction::Restart {
                request: request(args)?,
                service: Some(name.to_string()),
            }
        }
        ["restart", args @ ..] => ComposeAction::Restart {
            request: request(args)?,
            service: None,
        },
        ["up", "-d" | "--detach", args @ ..] | ["up", args @ ..] => ComposeAction::Up {
            request: request(args)?,
        },
        ["down", args @ ..] => ComposeAction::Down {
            request: request(args)?,
        },
        ["ps"] => ComposeAction::Ps {},
        ["logs"] => ComposeAction::Logs { service: None },
        ["logs", name] if model.services.contains_key(*name) => ComposeAction::Logs {
            service: Some(name.to_string()),
        },
        _ => bail!("unsupported Compose operation or option"),
    };
    let project = serde_json::to_value(model)?;
    if project != skifflet_client::counter() && skifflet_client::settings(&project).is_none() {
        skifflet_client::OciProject::parse(&project)?;
    }
    let logs = matches!(action, ComposeAction::Logs { .. });
    let op = Operation::Compose { project, action };
    let mut client = Client::local();
    let end = Instant::now() + Duration::from_secs(65);
    let mut reply = client.call(&op)?;
    while reply["outcome"] == "pending" && Instant::now() < end {
        thread::sleep(Duration::from_millis(100));
        reply = client.call(&op)?;
    }
    if json {
        println!("{reply}");
    } else if let Some(rows) = reply["items"].as_array() {
        if !logs {
            println!("SERVICE\tPHASE\tHEALTH\tRESTARTS\tINVOCATION\tPUBLISHED");
        }
        for row in rows {
            let name = row["service"].as_str().context("missing service")?;
            if logs {
                for line in row["lines"].as_array().context("missing logs")? {
                    println!("{name} | {}", line.as_str().context("invalid line")?);
                }
            } else {
                println!(
                    "{}\t{}\t{}\t{}\t{}\t{}",
                    name,
                    row["phase"].as_str().unwrap_or("-"),
                    row["health"].as_str().unwrap_or("-"),
                    row["restarts"].as_u64().unwrap_or(0),
                    row["invocation"].as_str().unwrap_or("-"),
                    row["published"].as_str().unwrap_or("-")
                );
            }
        }
    } else {
        println!("{}", serde_json::to_string_pretty(&reply)?);
    }
    if reply["outcome"] != "ok" {
        std::process::exit(1);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn named_internal_network_and_loopback_mapping() {
        let file=format!("name: demo\nnetworks:\n  bus: {{internal: true}}\nservices:\n  proxy:\n    image: demo@sha256:{}\n    networks: [bus]\n    read_only: true\n    pull_policy: never\n    ports: ['127.0.0.1:18080:8888']\n    mem_limit: 96m\n    cpus: '0.25'\n    pids_limit: 16\n","a".repeat(64));
        let model = serde_json::to_value(parse_named(&file, None).unwrap()).unwrap();
        let parsed = skifflet_client::OciProject::parse(&model).unwrap();
        assert_eq!(parsed.network, "demo_bus");
        assert_eq!(parsed.jobs[0].options.cpu_millis, 250);
        assert_eq!(parsed.jobs[0].options.target().unwrap(), Some(8888));
        for bad in [
            file.replace("[bus]", "[public]"),
            file.replace("internal: true", "external: true"),
            file.replace("96m", "512m"),
        ] {
            assert!(parse_named(&bad, None).is_err());
        }
    }
    #[test]
    fn reviewed_servers_only() {
        let yaml = include_str!("../../../../validation/v060/compose.yaml");
        let model = serde_json::to_value(parse_named(yaml, None).unwrap()).unwrap();
        assert_eq!(model, skifflet_client::servers());
        for (old, new) in [
            ("on-failure:2", "always"),
            ("skifflet\"", "$HOME\""),
            ("probe-redis", "probe-nginx"),
            ("1s", "0s"),
            ("service_healthy", "service_started"),
        ] {
            if let Ok(p) = parse_named(&yaml.replace(old, new), None) {
                assert_ne!(serde_json::to_value(p).unwrap(), model)
            }
        }
    }
    const SAMPLE: &str = include_str!("../../../../validation/v050/compose.yaml");
    #[test]
    fn only_the_reviewed_project_is_executable() {
        let normalized =
            |text: &str| serde_json::to_value(parse_named(text, None).unwrap()).unwrap();
        assert_eq!(normalized(SAMPLE), skifflet_client::counter());
        for (old, new) in [
            ("18080", "18081"),
            ("counter-web", "counter-db"),
            ("name: counter", "name: other"),
            ("depends_on: [db]", "depends_on: []"),
            ("644c1a", "544c1a"),
        ] {
            assert_ne!(
                normalized(&SAMPLE.replace(old, new)),
                skifflet_client::counter()
            );
        }
        assert!(request(&["-v"]).is_err());
    }
}
