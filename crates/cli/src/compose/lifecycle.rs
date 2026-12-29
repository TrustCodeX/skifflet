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
        ["up", "-d" | "--detach", args @ ..] | ["up", args @ ..] => ComposeAction::Up {
            request: request(args)?,
        },
        ["down", args @ ..] => ComposeAction::Down {
            request: request(args)?,
        },
        ["ps"] => ComposeAction::Ps {},
        ["logs"] => ComposeAction::Logs { service: None },
        ["logs", name @ ("web" | "db")] => ComposeAction::Logs {
            service: Some(name.to_string()),
        },
        _ => bail!("unsupported Compose operation or option"),
    };
    let project = serde_json::to_value(model)?;
    ensure!(
        project == skifflet_client::counter(),
        "execution requires the exact reviewed counter project in validation/v050/compose.yaml"
    );
    let logs = matches!(action, ComposeAction::Logs { .. });
    let op = Operation::Compose { project, action };
    let mut client = Client::local();
    let end = Instant::now() + Duration::from_secs(20);
    let mut reply = client.call(&op)?;
    while reply["outcome"] == "pending" && Instant::now() < end {
        thread::sleep(Duration::from_millis(100));
        reply = client.call(&op)?;
    }
    if json {
        println!("{reply}");
    } else if let Some(rows) = reply["items"].as_array() {
        if !logs {
            println!("SERVICE\tPHASE\tINVOCATION\tPUBLISHED");
        }
        for row in rows {
            let name = row["service"].as_str().context("missing service")?;
            if logs {
                for line in row["lines"].as_array().context("missing logs")? {
                    println!("{name} | {}", line.as_str().context("invalid line")?);
                }
            } else {
                println!(
                    "{}\t{}\t{}\t{}",
                    name,
                    row["phase"].as_str().unwrap_or("-"),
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
