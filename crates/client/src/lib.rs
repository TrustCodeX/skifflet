//! Experimental Linux-only protocol. One negotiated operation per connection.
use anyhow::{ensure, Result};
use serde::{de::DeserializeOwned, Deserialize, Serialize};
use serde_json::Value;
use std::{
    io::{Read, Write},
    os::{fd::AsRawFd, unix::net::UnixStream},
    time::{Duration, Instant},
};

mod compose;
pub mod control;
pub mod inventory;
pub mod jobs;
pub mod pty;
pub use compose::{
    account, compose_bind, file_secret, key as compose_key, output_bind, scratch_mount,
    volume_target, Job as ComposeJob, Links, OciProject, Probe,
};
mod launch;
pub use launch::{cpu, valid_name, Launch};
pub const SOCKET: &str = "/run/skifflet-v0380/api.sock";
pub const VERSION: [u16; 2] = [0, 2];
pub const MAX_POLICY: usize = 16384;
// Leave room for JSON escaping in the native policy command envelope.
pub const MAX_REQUEST: usize = 2 * MAX_POLICY + 1024;
pub const MAX_REPLY: usize = 65536;

#[derive(Serialize, Deserialize, Debug)]
#[serde(deny_unknown_fields)]
pub struct Hello {
    pub versions: Vec<[u16; 2]>,
}

#[derive(Serialize, Deserialize, Debug)]
pub struct Session {
    pub version: [u16; 2],
    pub engine: String,
    pub boot: String,
    pub capabilities: Vec<String>,
    pub scope: String,
    pub max_request: usize,
    pub max_reply: usize,
}

#[derive(Serialize, Deserialize, Debug)]
#[serde(deny_unknown_fields)]
pub struct Request {
    pub version: [u16; 2],
    pub operation: Operation,
}

#[derive(Serialize, Deserialize, Debug, PartialEq)]
#[serde(tag = "command", rename_all = "lowercase", deny_unknown_fields)]
pub enum ComposeAction {
    Up {
        request: String,
    },
    Down {
        request: String,
    },
    Apply {
        request: String,
        generation: String,
        revision: String,
    },
    Stop {
        request: String,
    },
    Restart {
        request: String,
        service: Option<String>,
    },
    Plan {},
    Ps {},
    Logs {
        service: Option<String>,
    },
}

pub fn servers() -> Value {
    serde_json::from_str(include_str!("../../../validation/v060/normalized.json"))
        .expect("reviewed server model")
}

/// Only the two synthetic values and the bounded retry count may vary.
/// Compare all other declarations with the reviewed effective model.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Settings {
    pub site: String,
    pub cache: String,
    pub retries: u8,
}

pub fn settings(model: &Value) -> Option<Settings> {
    let nginx = &model["services"]["nginx"];
    let redis = &model["services"]["redis"];
    let site = nginx["environment"]["SITE_NAME"].as_str()?;
    let cache = redis["environment"]["CACHE_LIMIT"].as_str()?;
    let retries = match nginx["restart"].as_str()? {
        "no" => 0,
        "on-failure:1" => 1,
        "on-failure:2" => 2,
        _ => return None,
    };
    if !matches!(site, "skifflet" | "preview") || !matches!(cache, "4mb" | "8mb") {
        return None;
    }
    let mut expected = servers();
    expected["services"]["nginx"]["environment"]["SITE_NAME"] = site.into();
    expected["services"]["redis"]["environment"]["CACHE_LIMIT"] = cache.into();
    expected["services"]["nginx"]["restart"] = nginx["restart"].clone();
    (model == &expected).then(|| Settings {
        site: site.into(),
        cache: cache.into(),
        retries,
    })
}

pub fn counter() -> Value {
    serde_json::from_str(include_str!("../../../validation/v050/normalized.json"))
        .expect("reviewed Compose model")
}

#[derive(Serialize, Deserialize, Debug, PartialEq)]
#[serde(tag = "command", rename_all = "lowercase", deny_unknown_fields)]
pub enum PolicyAction {
    Show {},
    Validate { document: String },
    Apply { document: String },
    Revoke {},
}

#[derive(Serialize, Deserialize, Debug, PartialEq)]
#[serde(tag = "op", rename_all = "lowercase", deny_unknown_fields)]
pub enum Operation {
    Policy {
        action: PolicyAction,
    },
    Compose {
        project: Value,
        action: ComposeAction,
    },
    Catalog {
        project: Option<String>,
    },
    Info {},
    Images {},
    Volumes {},
    VolumeCreate {
        name: String,
    },
    VolumeInspect {
        name: String,
    },
    VolumeRemove {
        name: String,
        id: String,
    },
    ImageInspect {
        image: String,
    },
    History {
        before: Option<String>,
        limit: u8,
    },
    Rmi {
        image: String,
    },
    Pull {
        image: String,
    },
    Pullstatus {
        image: String,
        pull: String,
    },
    Ps {},
    Terminal {
        #[serde(default)]
        options: Launch,
        image: String,
        request: String,
    },
    Run {
        #[serde(default)]
        options: Launch,
        image: String,
        request: String,
        #[serde(default)]
        command: Vec<String>,
    },
    Inspect {
        invocation: String,
    },
    Wait {
        invocation: String,
    },
    Logs {
        invocation: String,
    },
    Stop {
        invocation: String,
        request: String,
    },
    Rm {
        invocation: String,
        request: String,
    },
}

pub fn console_path(key: &str) -> std::path::PathBuf {
    assert!(key.len() == 32 && key.bytes().all(|b| b.is_ascii_hexdigit()));
    std::path::Path::new(SOCKET).with_file_name(format!("pty-{key}"))
}

pub fn authenticate(socket: &UnixStream) -> Result<()> {
    require_uid(socket, 0)
}

pub fn require_uid(socket: &UnixStream, uid: u32) -> Result<()> {
    client_pid(socket, uid).map(|_| ())
}

pub fn client_pid(socket: &UnixStream, uid: u32) -> Result<u32> {
    let mut peer = libc::ucred {
        pid: 0,
        uid: !0,
        gid: !0,
    };
    let mut size = std::mem::size_of_val(&peer) as libc::socklen_t;
    // SO_PEERCRED returns the kernel credentials at connection time.
    let status = unsafe {
        libc::getsockopt(
            socket.as_raw_fd(),
            libc::SOL_SOCKET,
            libc::SO_PEERCRED,
            (&mut peer as *mut libc::ucred).cast(),
            &mut size,
        )
    };
    ensure!(
        status == 0 && size as usize == std::mem::size_of_val(&peer) && peer.uid == uid,
        "unexpected peer"
    );
    ensure!(peer.pid > 0, "missing peer process");
    Ok(peer.pid as u32)
}

pub fn send(socket: &mut UnixStream, msg: &impl Serialize, limit: usize) -> Result<()> {
    let data = serde_json::to_vec(msg)?;
    ensure!(data.len() <= limit, "oversized frame");
    socket.set_write_timeout(Some(Duration::from_millis(300)))?;
    socket.write_all(&(data.len() as u32).to_be_bytes())?;
    socket.write_all(&data)?;
    Ok(())
}

pub fn receive<T: DeserializeOwned>(
    socket: &mut UnixStream,
    limit: usize,
    deadline: Instant,
) -> Result<T> {
    let mut buf = vec![0; 4];
    for body in [false, true] {
        if body {
            let size = u32::from_be_bytes(buf[..].try_into()?) as usize;
            ensure!((1..=limit).contains(&size), "invalid frame size");
            buf.resize(size, 0);
        }
        let mut rest = buf.as_mut_slice();
        while !rest.is_empty() {
            socket.set_read_timeout(Some(deadline.saturating_duration_since(Instant::now())))?;
            let n = socket.read(rest)?;
            ensure!(n != 0, "truncated frame");
            rest = &mut rest[n..];
        }
    }
    Ok(serde_json::from_slice(&buf)?)
}

pub struct Client {
    identity: Option<(String, String)>,
}

impl Client {
    pub fn local() -> Self {
        Self { identity: None }
    }

    /// Never replay a mutation on transport failure. Keep the original request key.
    pub fn call(&mut self, operation: &Operation) -> Result<Value> {
        let mut socket = UnixStream::connect(SOCKET)?;
        authenticate(&socket)?;
        let deadline = Instant::now() + Duration::from_secs(20);
        send(
            &mut socket,
            &Hello {
                versions: vec![VERSION],
            },
            MAX_REQUEST,
        )?;
        let hello: Session = receive(&mut socket, MAX_REPLY, deadline)?;
        ensure!(
            hello.version == VERSION
                && hello.max_request == MAX_REQUEST
                && hello.max_reply == MAX_REPLY,
            "incompatible engine"
        );
        let identity = (hello.engine, hello.boot);
        ensure!(
            self.identity.get_or_insert_with(|| identity.clone()) == &identity,
            "engine or boot changed"
        );
        let mut op = serde_json::to_value(operation)?;
        if op["op"] == "compose"
            && matches!(
                op["action"]["command"].as_str(),
                Some("up" | "restart" | "apply" | "plan")
            )
        {
            if let Some(epoch) = hello
                .capabilities
                .iter()
                .find_map(|c| c.strip_prefix("compose-policy:"))
            {
                op["project"]["_policy"] = epoch.into();
            }
        }
        ensure!(
            hello.capabilities.iter().any(|name| op["op"] == *name),
            "unsupported operation"
        );
        send(
            &mut socket,
            &serde_json::json!({"version":VERSION,"operation":op}),
            MAX_REQUEST,
        )?;
        let reply: Value = receive(&mut socket, MAX_REPLY, deadline)?;
        ensure!(
            reply["version"] == serde_json::json!(VERSION),
            "incompatible reply"
        );
        Ok(reply)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn strict_schema() {
        for raw in [
            r#"{"op":"ps","extra":0}"#,
            r#"{"op":"run","image":"alpine","image":"other","request":"k"}"#,
            r#"{"op":"run","image":"alpine","request":"k","args":["sh"]}"#,
            r#"{"op":"controller"}"#,
            r#"{"op":"catalog","url":"invalid"}"#,
            r#"{"op":"catalog","project":"a","project":"b"}"#,
        ] {
            assert!(serde_json::from_str::<Operation>(raw).is_err());
        }
    }
    #[test]
    fn reject_lengths_and_truncation() {
        for bytes in [&[0, 0, 0, 0][..], &[0, 1, 0, 1], &[0, 0, 0, 4, 123]] {
            let (mut a, mut b) = UnixStream::pair().unwrap();
            a.write_all(bytes).unwrap();
            drop(a);
            assert!(
                receive::<Value>(&mut b, MAX_REQUEST, Instant::now() + Duration::from_secs(1))
                    .is_err()
            );
        }
    }
}
