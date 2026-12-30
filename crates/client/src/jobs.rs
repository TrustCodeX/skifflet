//! No host paths, privileged flags, arbitrary signals or registry credentials.
use serde::{Deserialize, Serialize};
#[derive(Debug, Serialize, Deserialize, Clone, Default, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Resources {
    pub env: Vec<String>,
    pub volume: Option<Mount>,
    // The only mapping in this protocol is loopback 18080 -> 8080/tcp.
    pub publish: bool,
}
#[derive(Debug, Serialize, Deserialize, Clone, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Mount {
    pub name: String,
    pub readonly: bool,
}
pub const UID: u32 = 65524;
pub const SOCKET: &str = "/run/skifflet-v0280-jobs/native.sock";
pub const MAX: usize = 2048;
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
    Output,
    Remove,
}
