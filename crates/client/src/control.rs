//! Dedicated principal and protocol. No native operator commands or caller-supplied project.
use serde::{Deserialize, Serialize};
pub const UID: u32 = 65525;
pub const SOCKET: &str = "/run/skifflet-v0240-control/lifecycle.sock";
pub const MAX: usize = 512;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Action {
    Start,
    Stop,
    Restart,
    Remove,
}

#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "lowercase")]
pub enum Request {
    Apply { action: Action, target: String },
    Status { receipt: String },
}
#[derive(Debug, Serialize, Deserialize, PartialEq, Eq)]
pub enum Outcome {
    Done,
    Unchanged,
    Pending(String),
    Missing,
    Conflict,
    Denied,
    Failed,
}

pub fn valid_target(s: &str) -> bool {
    (1..=160).contains(&s.len())
        && s.bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"_-".contains(&b))
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn no_client_selected_scope() {
        for input in [
            r#"{"apply":{"action":"remove","target":"a","force":true}}"#,
            r#"{"apply":{"action":"start","target":"b","project":"other"}}"#,
            r#"{"apply":{"action":"create","target":"b"}}"#,
        ] {
            assert!(serde_json::from_str::<Request>(input).is_err());
        }
        for k in ["", "a/b", "..", "%00", "a?force=1"] {
            assert!(!valid_target(k));
        }
    }
}
