//! One reader, one operator-selected project, no request payload.
use serde::{Deserialize, Serialize};

pub const SOCKET: &str = "/run/skifflet-v0240-reader/inventory.sock";
pub const UID: u32 = 65526;
pub const MAX: usize = 65536;
pub const LOGS: &str = "/run/skifflet-v0240-reader/logs.sock";

#[derive(Serialize, Deserialize, Debug, Default)]
#[serde(deny_unknown_fields)]
pub struct Details {
    pub instance: String,
    pub config: String,
    pub compressed: u64,
    pub uid: u32,
    pub readonly: bool,
    pub cpu_millis: u16,
    pub memory: u64,
    pub pids: u16,
    pub networks: Vec<Network>,
    pub mounts: Vec<Mount>,
    pub sample: Option<Sample>,
}
#[derive(Serialize, Deserialize, Debug)]
#[serde(deny_unknown_fields)]
pub struct Mount {
    pub name: String,
    pub target: String,
    pub writable: bool,
}
#[derive(Serialize, Deserialize, Debug)]
#[serde(deny_unknown_fields)]
pub struct Network {
    pub id: String,
    pub name: String,
    pub address: Option<String>,
}
#[derive(Serialize, Deserialize, Debug)]
#[serde(deny_unknown_fields)]
pub struct Sample {
    pub timestamp: u64,
    pub cpu_ns: u64,
    pub system_ns: u64,
    pub cpus: u64,
    pub memory: u64,
    pub inactive_file: u64,
    pub tasks: u64,
    pub rx: u64,
    pub tx: u64,
    pub block_bytes: Option<[u64; 2]>,
}
#[derive(Serialize, Deserialize, Debug)]
#[serde(deny_unknown_fields)]
pub struct Messages {
    pub instance: String,
    pub lines: Vec<String>,
}

#[derive(Serialize, Deserialize, Debug)]
#[serde(deny_unknown_fields)]
pub struct Entry {
    pub id: String,
    pub details: Details,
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
    pub volumes: Vec<String>,
    pub entries: Vec<Entry>,
}
