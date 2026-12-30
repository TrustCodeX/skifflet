//! One reader, one operator-selected project, no request payload.
use serde::{Deserialize, Serialize};

pub const SOCKET: &str = "/run/skifflet-v0220-reader/inventory.sock";
pub const UID: u32 = 65526;
pub const MAX: usize = 16384;

#[derive(Serialize, Deserialize, Debug)]
#[serde(deny_unknown_fields)]
pub struct Entry {
    pub id: String,
    pub service: String,
    pub image: String,
    pub executable: String,
    pub created: u64,
    pub health: String,
    /// Present only for a stopped container with a confirmed exit code.
    pub exit: Option<i64>,
}

#[derive(Serialize, Deserialize, Debug)]
#[serde(deny_unknown_fields)]
pub struct Snapshot {
    pub project: String,
    pub entries: Vec<Entry>,
}
