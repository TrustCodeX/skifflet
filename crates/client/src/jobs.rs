//! No host paths, privileged flags, arbitrary signals or registry credentials.
use serde::{Deserialize, Serialize};
#[derive(Debug, Serialize, Deserialize, Clone, Default, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Resources {
    pub env: Vec<String>,
    pub volumes: Vec<Mount>,
    pub ports: Vec<Port>,
    pub detached: bool,
    #[serde(default)]
    pub init: bool,
    #[serde(default)]
    pub restart: Restart,
}

#[derive(Debug, Serialize, Deserialize, Clone, Copy, Default, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Restart {
    #[default]
    No,
    OnFailure(u8),
    UnlessStopped,
}

#[derive(Debug, Serialize, Deserialize, Clone, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Port {
    pub host: u16,
    pub target: u16,
}
impl Resources {
    pub fn distinct(&self) -> bool {
        self.volumes.len() <= 2
            && self.ports.len() <= 2
            && self.volumes.iter().enumerate().all(|(i, m)| {
                self.volumes[..i]
                    .iter()
                    .all(|other| m.name != other.name && m.target != other.target)
            })
            && self.ports.iter().enumerate().all(|(i, p)| {
                self.ports[..i]
                    .iter()
                    .all(|other| p.host != other.host && p.target != other.target)
            })
    }
}
#[derive(Debug, Serialize, Deserialize, Clone, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Mount {
    pub name: String,
    pub target: String,
    pub readonly: bool,
}
/// Only the dedicated adapter may reach the engine's jobs socket.
pub const UID: u32 = 65523;
/// The Docker CLI can reach only the separate Docker API socket.
pub const CLIENT_UID: u32 = 65522;
pub const SOCKET: &str = "/run/skifflet-v0320-jobs/native.sock";
pub const MAX: usize = 4096;
pub const STREAM: usize = 4096;
// JSON byte arrays need at most four characters per byte, plus object metadata.
pub const REPLY: usize = 8 * STREAM + 8192;
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub enum Request {
    Pull {
        image: String,
        poll: Option<String>,
    },
    Create {
        image: String,
        name: Option<String>,
        argv: Vec<String>,
        #[serde(default)]
        terminal: Option<[u16; 2]>,
        #[serde(default)]
        resources: Resources,
    },
    List,
    ExecCreate {
        target: String,
    },
    ExecStart {
        id: String,
        size: [u16; 2],
    },
    ExecInspect {
        id: String,
    },
    Attach {
        id: String,
    },
    Resize {
        id: String,
        size: [u16; 2],
    },
    Member {
        target: String,
        action: Action,
    },
}
#[derive(Debug, Serialize, Deserialize, Clone, Copy, PartialEq, Eq)]
pub enum Action {
    Inspect,
    Start,
    Stop,
    Output,
    Remove,
}
