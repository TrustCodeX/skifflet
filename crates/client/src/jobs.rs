//! No paths, environment, privileged flags, arbitrary signals or registry credentials.
use serde::{Deserialize, Serialize};
pub const UID: u32 = 65524;
pub const SOCKET: &str = "/run/skifflet-v0250-jobs/native.sock";
pub const MAX: usize = 2048;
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
    },
    List,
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
