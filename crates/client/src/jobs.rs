//! No host paths, privileged flags, arbitrary signals or registry credentials.
use serde::{Deserialize, Serialize};
#[derive(Debug, Serialize, Deserialize, Clone, Default, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Resources {
    #[serde(default, skip_serializing_if = "Limits::is_host")]
    pub limits: Limits,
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
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub enum ImageAction {
    List,
    Inspect { source: String },
    Tag { source: String, target: String },
    Remove { source: String },
    Prune,
}

impl ImageAction {
    pub fn writes(&self) -> bool {
        !matches!(self, Self::List | Self::Inspect { .. })
    }
}

/// Only the dedicated adapter may reach the engine's jobs socket.
pub const UID: u32 = 65516;
pub const SOCKET: &str = "/run/skifflet-v0380-jobs/native.sock";
pub const MAX: usize = 4096;
pub const STREAM: usize = 4096;
// JSON byte arrays need at most four characters per byte, plus object metadata.
pub const REPLY: usize = 8 * STREAM + 8192;
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub enum Request {
    Images(ImageAction),
    Pull {
        peer: u32,
        image: String,
        poll: Option<String>,
    },
    Create {
        peer: u32,
        #[serde(default)]
        requested: RequestedLimits,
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

/// The standalone ceiling also provides the legacy exact grant defaults.
#[derive(Debug, Serialize, Deserialize, Clone, Copy, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Limits {
    pub cpu_millis: u16,
    pub memory_mib: u16,
    pub pids: u16,
}

impl Default for Limits {
    fn default() -> Self {
        Self {
            cpu_millis: 1000,
            memory_mib: 64,
            pids: 32,
        }
    }
}

impl Limits {
    pub fn is_host(&self) -> bool {
        *self == Self::default()
    }

    pub fn within(&self, max: Self) -> bool {
        (10..=max.cpu_millis).contains(&self.cpu_millis)
            && (16..=max.memory_mib).contains(&self.memory_mib)
            && (4..=max.pids).contains(&self.pids)
    }
}

/// Only create may carry unresolved limits. Never persist this shape.
#[derive(Debug, Default, Serialize, Deserialize, Clone, Copy)]
#[serde(deny_unknown_fields)]
pub struct RequestedLimits {
    pub cpu_millis: Option<u16>,
    pub memory_mib: Option<u16>,
    pub pids: Option<u16>,
}

impl RequestedLimits {
    pub fn resolve(self, max: Limits) -> Option<Limits> {
        let value = Limits {
            cpu_millis: self.cpu_millis.unwrap_or(max.cpu_millis),
            memory_mib: self.memory_mib.unwrap_or(max.memory_mib),
            pids: self.pids.unwrap_or(max.pids),
        };
        (max.within(Limits::default()) && value.within(max)).then_some(value)
    }
}
