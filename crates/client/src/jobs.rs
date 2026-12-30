//! No paths, environment, privileged flags, arbitrary signals or registry credentials.
use serde::{Deserialize, Serialize};
pub const UID: u32 = 65524;
pub const SOCKET: &str = "/run/skifflet-v0270-jobs/native.sock";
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
