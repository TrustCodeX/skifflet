//! Short-lived OCI commands. Keep durable automation on the request-key API.
use anyhow::{ensure, Context, Result};
use serde_json::Value;
use skifflet_client::{Client, Operation::*};
use std::{
    thread,
    time::{Duration, Instant},
};

fn reference(image: &str) -> String {
    if image.contains(':') {
        image.into()
    } else {
        format!("{image}:latest")
    }
}

fn key() -> Result<String> {
    Ok(std::fs::read_to_string("/proc/sys/kernel/random/uuid")?
        .trim()
        .replace('-', ""))
}

fn wait(client: &mut Client, id: &str, clean: bool) -> Result<Value> {
    let until = Instant::now() + Duration::from_secs(15);
    let op = Wait {
        invocation: id.into(),
    };
    loop {
        let state = client.call(&op)?;
        if state["outcome"] == "complete" && (!clean || state["clean"] == true) {
            return Ok(state);
        }
        ensure!(
            matches!(state["outcome"].as_str(), Some("complete" | "pending"))
                && Instant::now() < until,
            "check invocation {id}: {state}"
        );
        thread::sleep(Duration::from_millis(75));
    }
}

pub fn run(
    image: &str,
    args: &[String],
    terminal: bool,
    options: skifflet_client::Launch,
) -> Result<i32> {
    let mut client = Client::local();
    let image = reference(image);
    let info = client.call(&ImageInspect {
        image: image.clone(),
    })?;
    ensure!(
        info["image"]
            .as_str()
            .is_some_and(|s| s.starts_with("oci@sha256:")),
        "pull an admitted OCI image first"
    );
    let request = key()?;
    let mut owner = terminal
        .then(|| crate::terminal::Owner::bind(&request))
        .transpose()?;
    let op = if terminal {
        Terminal {
            options,
            image,
            request: request.clone(),
        }
    } else {
        Run {
            options,
            image,
            request: request.clone(),
            command: args.to_vec(),
        }
    };
    let reply = client.call(&op)?;
    ensure!(reply["outcome"] == "accepted", "run refused: {reply}");
    let id = reply["invocation"].as_str().context("missing invocation")?;
    if let Some(session) = &mut owner {
        if let Err(error) = session.attach() {
            drop(owner);
            let _ = client.call(&Stop {
                invocation: id.into(),
                request: format!("stop-{request}"),
            });
            let _ = wait(&mut client, id, true);
            return Err(error);
        }
    }
    let state = wait(&mut client, id, false)?;
    let logs = (!terminal).then(|| {
        client.call(&Logs {
            invocation: id.into(),
        })
    });
    let removed = client.call(&Rm {
        invocation: id.into(),
        request: format!("rm-{request}"),
    })?;
    ensure!(removed["outcome"] == "accepted", "cleanup refused for {id}");
    wait(&mut client, id, true)?;
    if let Some(logs) = logs {
        for line in logs?["lines"]
            .as_array()
            .context("missing journal snapshot")?
        {
            let s = line.as_str().context("invalid journal entry")?;
            ensure!(!s.chars().any(char::is_control));
            println!("{s}");
        }
    }
    ensure!(
        state["result"]["source"] == "main",
        "no application result for {id}"
    );
    Ok(state["result"]["code"]
        .as_u64()
        .context("no normal exit")?
        .try_into()?)
}

#[cfg(test)]
mod tests {
    #[test]
    fn defaults_are_local_to_foreground_runs() {
        assert_eq!(super::reference("alpine"), "alpine:latest");
        for name in ["busybox:1.37.0-musl", "oci@sha256:abc"] {
            assert_eq!(super::reference(name), name);
        }
    }
}
