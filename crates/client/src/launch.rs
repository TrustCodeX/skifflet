//! Explicit local job inputs. Only the controller decides which keys are authorized.
use anyhow::{ensure, Result};
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(default, deny_unknown_fields)]
pub struct Launch {
    pub env: Vec<String>,
    pub memory_mib: u16,
    pub cpu_millis: u16,
    pub pids: u16,
}
impl Default for Launch {
    fn default() -> Self {
        Self {
            env: vec![],
            memory_mib: 64,
            cpu_millis: 500,
            pids: 32,
        }
    }
}
pub fn valid_name(s: &str) -> bool {
    (1..=64).contains(&s.len())
        && s.bytes()
            .enumerate()
            .all(|(i, b)| b == b'_' || b.is_ascii_alphabetic() || (i > 0 && b.is_ascii_digit()))
        && !matches!(s, "PATH" | "ENV" | "BASH_ENV" | "TERM" | "HISTFILE" | "PS1")
        && !s.starts_with("LD_")
}
impl Launch {
    pub fn validate(&self) -> Result<()> {
        ensure!(
            (16..=256).contains(&self.memory_mib),
            "expected 16 to 256 MiB"
        );
        ensure!(
            (10..=1000).contains(&self.cpu_millis),
            "expected 0.01 to 1 CPU"
        );
        ensure!((4..=64).contains(&self.pids), "expected 4 to 64 tasks");
        ensure!(
            self.env.len() <= 16 && serde_json::to_vec(&self.env)?.len() <= 1024,
            "environment budget"
        );
        let mut seen = BTreeSet::new();
        for pair in &self.env {
            let Some((key, _)) = pair.split_once('=') else {
                anyhow::bail!("explicit KEY=value required")
            };
            ensure!(
                valid_name(key)
                    && seen.insert(key)
                    && pair.len() <= 256
                    && !pair.chars().any(char::is_control),
                "invalid or duplicate assignment"
            );
        }
        Ok(())
    }
    pub fn controls(&self) -> [(&'static str, String); 3] {
        [
            ("pids.max", self.pids.to_string()),
            ("memory.max", (u64::from(self.memory_mib) << 20).to_string()),
            (
                "cpu.max",
                format!("{} 100000", u32::from(self.cpu_millis) * 100),
            ),
        ]
    }
    pub fn keys(&self) -> impl Iterator<Item = &str> {
        self.env
            .iter()
            .filter_map(|s| s.split_once('=').map(|(k, _)| k))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn request_bounds_and_cgroup_units() {
        let options = Launch {
            memory_mib: 256,
            cpu_millis: 750,
            pids: 64,
            ..Launch::default()
        };
        assert!(options.validate().is_ok());
        assert_eq!(
            options.controls(),
            [
                ("pids.max", "64".into()),
                ("memory.max", "268435456".into()),
                ("cpu.max", "75000 100000".into())
            ]
        );
        for json in [
            r#"{"pids":65}"#,
            r#"{"memory_mib":257}"#,
            r#"{"cpu_millis":1001}"#,
            r#"{"pids":0}"#,
        ] {
            assert!(serde_json::from_str::<Launch>(json)
                .unwrap()
                .validate()
                .is_err());
        }
    }
    #[test]
    fn require_literal_assignments() {
        for env in [
            vec!["KEY"],
            vec!["A=a", "A=b"],
            vec!["A=\n"],
            vec!["1KEY=x"],
            vec!["PATH=x"],
            vec!["LD_PRELOAD=x"],
        ] {
            let options = Launch {
                env: env.into_iter().map(String::from).collect(),
                ..Launch::default()
            };
            assert!(options.validate().is_err());
        }
    }
}
