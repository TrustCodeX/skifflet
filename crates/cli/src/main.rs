mod compose;
mod foreground;
mod launch;
mod terminal;
use anyhow::{bail, Result};
use skifflet_client::{Client, Operation::*};
use std::{
    env, thread,
    time::{Duration, Instant},
};

const HELP: &str = "skifflet info | images | ps [-a [--before INVOCATION]]
skifflet catalog [--project NAME] [--json]
skifflet policy show | revoke
skifflet policy validate FILE | apply FILE (use - for stdin)
skifflet compose [--env-file FILE] [-f FILE] up [-d] [--expect GENERATION REVISION] [--request KEY]
skifflet compose [-f FILE] stop | restart [SERVICE] | down [--request KEY]
skifflet compose [--env-file FILE] [-f FILE] ps | logs [SERVICE]
skifflet compose [--env-file FILE] [-p PROJECT] -f FILE config [--format json | --volumes]
skifflet compose [--env-file FILE] [-p PROJECT] -f FILE plan [--local]
skifflet compose [--env-file FILE] [-p PROJECT] -f FILE impact TARGET [--from CONSUMER]
skifflet volume ls | volume (create|inspect) NAME | volume rm NAME --id ID
skifflet image inspect IMAGE
skifflet pull IMAGE | rmi IMAGE
skifflet run -it IMAGE sh (Ctrl-] aborts)
skifflet run [-e KEY=VALUE] [--memory 128m] [--cpus 0.5] [--pids-limit 32] IMAGE [COMMAND [ARG ...]]
skifflet run --network private --name LABEL [-p 127.0.0.1:18080:PORT] IMAGE [COMMAND [ARG ...]]
skifflet run IMAGE --request KEY
skifflet run oci@sha256:DIGEST --request KEY [-- ARG ...]
skifflet run alpine --request KEY -- (id -u | sleep 8)
skifflet run alpine --request KEY --network lab [--publish 127.0.0.1:18080:8080] -- web
skifflet run alpine --request KEY --network lab -- client
skifflet run alpine --request KEY --volume NAME:/data[:ro] -- COMMAND
skifflet run alpine --request KEY --bind input:/input:ro -- COMMAND
skifflet run alpine --request KEY --writable-root -- COMMAND
Storage jobs accept only the fixed commands documented in validation/v030.
skifflet (inspect|logs|wait) INVOCATION
skifflet (stop|rm) INVOCATION --request KEY
Append --json for machine output. Linux amd64 lab only.";

fn policy_action(args: &[&str]) -> Result<skifflet_client::PolicyAction> {
    use skifflet_client::{PolicyAction::*, MAX_POLICY};
    use std::io::Read;
    match args {
        ["show"] => Ok(Show {}),
        ["revoke"] => Ok(Revoke {}),
        [kind @ ("validate" | "apply"), path] => {
            let source: Box<dyn Read> = if *path == "-" {
                Box::new(std::io::stdin())
            } else {
                Box::new(std::fs::File::open(path)?)
            };
            let mut document = String::new();
            source
                .take(MAX_POLICY as u64 + 1)
                .read_to_string(&mut document)?;
            anyhow::ensure!(
                document.len() <= MAX_POLICY,
                "policy exceeds {MAX_POLICY} bytes"
            );
            Ok(if *kind == "apply" {
                Apply { document }
            } else {
                Validate { document }
            })
        }
        _ => bail!("expected policy show, validate FILE, apply FILE or revoke"),
    }
}

fn main() -> Result<()> {
    let mut args = env::args().skip(1).collect::<Vec<_>>();
    let options = launch::parse(&mut args)?;
    if let [op, flag, image, shell] = args.as_slice() {
        if op == "run" && flag == "-it" && shell == "sh" {
            std::process::exit(foreground::run(image, &[], true, options)?);
        }
    }
    if let [op, image] = args.as_slice() {
        if op == "run" && !image.starts_with('-') {
            std::process::exit(foreground::run(image, &[], false, options)?);
        }
    }
    // Everything after the foreground image is literal argv, including --json.
    if let [op, image, first, ..] = args.as_slice() {
        if op == "run"
            && first != "--request"
            && !image.starts_with('-')
            && !first.starts_with("--")
        {
            std::process::exit(foreground::run(image, &args[2..], false, options)?);
        }
    }
    let json = args.last().is_some_and(|a| a == "--json");
    if json {
        args.pop();
    }
    let args = args.iter().map(String::as_str).collect::<Vec<_>>();
    let op = match args.as_slice() {
        [] | ["--help"] | ["help"] => {
            println!("{HELP}");
            return Ok(());
        }
        ["--version"] | ["version"] => {
            println!("skifflet {}", env!("CARGO_PKG_VERSION"));
            return Ok(());
        }
        ["catalog"] => Catalog { project: None },
        ["catalog", "--project", name] if skifflet_client::compose_key(name) => Catalog {
            project: Some((*name).into()),
        },
        ["compose", rest @ ..] => {
            let (settings, rest) = match rest {
                ["--env-file", file, tail @ ..] => (Some(*file), tail),
                _ => (None, rest),
            };
            let (project, path, command) = match rest {
                ["-p", project, "-f", path, command @ ..] => (Some(*project), *path, command),
                ["-f", path, command @ ..] => (None, *path, command),
                ["stop" | "restart" | "up" | "down" | "ps" | "logs", ..] => {
                    (None, "compose.yaml", rest)
                }
                _ => bail!("{HELP}"),
            };
            let load = || compose::load(path, project, settings);
            let output = match command {
                ["stop" | "restart" | "up" | "ps" | "logs" | "down", ..] => {
                    return compose::lifecycle::execute(load()?, command, json)
                }
                ["config", "--volumes"] => {
                    let project = load()?;
                    let keys = project.volume_keys();
                    if json {
                        println!("{}", serde_json::to_string(&keys)?);
                    } else {
                        for key in keys {
                            println!("{key}");
                        }
                    }
                    return Ok(());
                }
                ["config"] | ["config", "--format", "json"] => serde_json::to_value(load()?)?,
                ["impact", target] => load()?.impact(target, None)?,
                ["impact", target, "--from", consumer] => load()?.impact(target, Some(consumer))?,
                ["plan"] | ["plan", "--local"] => {
                    compose::plan::review(&load()?, command.len() == 2)?
                }
                _ => bail!("{HELP}"),
            };
            println!("{}", serde_json::to_string_pretty(&output)?);
            return Ok(());
        }
        ["policy", rest @ ..] => Policy {
            action: policy_action(rest)?,
        },
        ["info"] => Info {},
        ["ps"] => Ps {},
        ["ps", "-a" | "--all"] => History {
            before: None,
            limit: 32,
        },
        ["ps", "-a" | "--all", "--before", id] => History {
            before: Some(id.to_string()),
            limit: 32,
        },
        ["image", "inspect", image] => ImageInspect {
            image: image.to_string(),
        },
        ["volume", "ls"] => Volumes {},
        ["volume", "create", name] => VolumeCreate {
            name: name.to_string(),
        },
        ["volume", "inspect", name] => VolumeInspect {
            name: name.to_string(),
        },
        ["volume", "rm", name, "--id", id] => VolumeRemove {
            name: name.to_string(),
            id: id.to_string(),
        },
        ["images"] => Images {},
        ["rmi", image] => Rmi {
            image: image.to_string(),
        },
        ["pull", image] => Pull {
            image: image.to_string(),
        },
        ["run", image, "--request", key, args @ ..] => {
            // Keep storage selection in the canonical run request for exact replay.
            let command = match args {
                [] => args,
                ["--", first, ..] if !first.starts_with("--") => &args[1..],
                ["--network", _, "--", _]
                | ["--network", _, "--publish", _, "--", _]
                | ["--volume" | "--bind", _, "--", _, ..]
                | ["--writable-root", "--", _, ..] => args,
                _ => bail!("{HELP}"),
            };
            Run {
                options,
                image: image.to_string(),
                request: key.to_string(),
                command: command.iter().map(|s| s.to_string()).collect(),
            }
        }
        ["inspect", id] => Inspect {
            invocation: id.to_string(),
        },
        ["logs", id] => Logs {
            invocation: id.to_string(),
        },
        ["wait", id] => Wait {
            invocation: id.to_string(),
        },
        ["stop", id, "--request", key] => Stop {
            invocation: id.to_string(),
            request: key.to_string(),
        },
        ["rm", id, "--request", key] => Rm {
            invocation: id.to_string(),
            request: key.to_string(),
        },
        _ => bail!("{HELP}"),
    };
    let mut client = Client::local();
    let end =
        Instant::now() + Duration::from_secs(if matches!(op, Pull { .. }) { 100 } else { 12 });
    let mut reply = client.call(&op)?;
    let poll = match &op {
        Pull { image } if reply["outcome"] == "pending" => Some(Pullstatus {
            image: image.clone(),
            pull: reply["pull"]
                .as_str()
                .ok_or_else(|| anyhow::anyhow!("missing pull identity"))?
                .to_owned(),
        }),
        _ => None,
    };
    while (matches!(op, Wait { .. }) || poll.is_some()) && reply["outcome"] == "pending" {
        if Instant::now() >= end {
            reply["outcome"] = "deadline".into();
            break;
        }
        thread::sleep(Duration::from_millis(100));
        reply = client.call(poll.as_ref().unwrap_or(&op))?;
    }
    if json {
        println!("{reply}");
    } else if let Some(rows) = reply["items"].as_array() {
        if matches!(op, Catalog { .. }) {
            println!("PROJECT\tSERVICE\tPHASE\tHEALTH\tLIVE INSTANCE\tBINDINGS");
            for row in rows {
                println!(
                    "{}\t{}\t{}\t{}\t{}\t{}",
                    row["project"].as_str().unwrap_or("-"),
                    row["service"].as_str().unwrap_or("-"),
                    row["phase"].as_str().unwrap_or("-"),
                    row["health"].as_str().unwrap_or("-"),
                    row["live_instance"].as_str().unwrap_or("-"),
                    row["bindings"]
                );
            }
            return Ok(());
        }
        if matches!(op, History { .. }) {
            println!("WORKLOAD\tINVOCATION\tPHASE\tEXIT\tCLEAN");
            for row in rows {
                let code = row["result"]["code"]
                    .as_i64()
                    .map(|v| v.to_string())
                    .unwrap_or_else(|| "-".to_string());
                println!(
                    "{}\t{}\t{}\t{}\t{}",
                    row["workload"].as_str().unwrap_or("-"),
                    row["invocation"].as_str().unwrap_or("-"),
                    row["phase"].as_str().unwrap_or("-"),
                    code,
                    row["clean"]
                );
            }
            if let Some(id) = reply["next"].as_str() {
                eprintln!("Next page: skifflet ps -a --before {id}");
            }
            return Ok(());
        }
        let keys = if matches!(op, Volumes {}) {
            ["name", "id", "driver"]
        } else if matches!(op, Images {}) {
            ["image", "tag", "digest"]
        } else {
            ["workload", "invocation", "phase"]
        };
        println!("{}", keys.join("\t").to_uppercase());
        for row in rows {
            println!(
                "{}",
                keys.map(|k| row[k].as_str().unwrap_or("-")).join("\t")
            );
        }
    } else if let Some(lines) = reply["lines"].as_array() {
        for line in lines {
            println!("{}", line.as_str().unwrap_or_default())
        }
        eprintln!("Coverage: {}", reply["coverage"]);
    } else {
        println!("{}", serde_json::to_string_pretty(&reply)?);
    }
    if !matches!(
        reply["outcome"].as_str(),
        Some("ok" | "accepted" | "complete")
    ) {
        std::process::exit(1)
    }
    Ok(())
}

#[cfg(test)]
mod policy_tests {
    use super::*;
    #[test]
    fn show_and_revoke_accept_no_paths() {
        assert!(policy_action(&["show"]).is_ok());
        assert!(policy_action(&["revoke"]).is_ok());
        assert!(policy_action(&["show", "other"]).is_err());
        assert!(policy_action(&["revoke", "other"]).is_err());
        assert!(policy_action(&["apply"]).is_err());
        assert!(policy_action(&["validate"]).is_err());
    }
}
