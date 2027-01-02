//! ADR 0097. The same validated intersection drives info and admission.
use crate::api::Launch;
use anyhow::{ensure, Result};
use serde::Serialize;
use serde_json::{json, Value};

#[derive(Serialize)]
pub struct Effective {
    cpu_millis: [u16; 2],
    memory_mib: [u16; 2],
    min_container_port: u16,
    max_env: usize,
    max_env_entry_bytes: usize,
    max_env_total_bytes: usize,
    max_workloads: usize,
}

impl Effective {
    pub fn checked(cpu: u16, memory: u16, count: usize) -> Result<Self> {
        // Reject malformed grants rather than silently accepting an
        // unsupported ceiling. Every admitted ceiling is already bounded.
        ensure!((50..=Launch::CPU_MAX).contains(&cpu));
        ensure!((Launch::MEMORY_MIN..=Launch::MEMORY_MAX).contains(&memory));
        ensure!((1..=20).contains(&count));
        Ok(Self {
            cpu_millis: [50, cpu],
            memory_mib: [Launch::MEMORY_MIN, memory],
            min_container_port: Launch::PORT_MIN,
            max_env: Launch::ENV_COUNT,
            max_env_entry_bytes: Launch::ENV_ENTRY,
            max_env_total_bytes: Launch::ENV_TOTAL,
            max_workloads: count,
        })
    }
    pub fn admits(&self, job: &Launch) -> bool {
        (self.cpu_millis[0]..=self.cpu_millis[1]).contains(&job.cpu_millis)
            && (self.memory_mib[0]..=self.memory_mib[1]).contains(&job.memory_mib)
            && job.pids == 64
            && job.validate().is_ok()
    }
    pub fn info(&self) -> Value {
        json!({"outcome":"ok","build":env!("CARGO_PKG_VERSION"),"limits":self})
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exact_example_and_boundaries() -> Result<()> {
        let d = Effective::checked(500, 64, 2)?;
        assert_eq!(
            d.info(),
            json!({"outcome":"ok","build":env!("CARGO_PKG_VERSION"),"limits":{
                "cpu_millis":[50,500],"memory_mib":[16,64],"min_container_port":1024,
                "max_env":16,"max_env_entry_bytes":256,"max_env_total_bytes":1024,"max_workloads":2
            }})
        );
        for (cpu, mem, n) in [(50, 16, 1), (500, 64, 2), (1000, 256, 20)] {
            let d = Effective::checked(cpu, mem, n)?;
            let job = Launch {
                cpu_millis: cpu,
                memory_mib: mem,
                pids: 64,
                ..Default::default()
            };
            assert!(d.admits(&job));
            for (c, m) in [(49, mem), (cpu + 1, mem), (cpu, 15), (cpu, mem + 1)] {
                assert!(!d.admits(&Launch {
                    cpu_millis: c,
                    memory_mib: m,
                    ..job.clone()
                }));
            }
            assert_eq!(d.info()["limits"]["max_workloads"], n);
        }
        for (cpu, memory, n) in [
            (49, 64, 1),
            (1001, 64, 1),
            (500, 15, 1),
            (500, 257, 1),
            (500, 64, 0),
            (500, 64, 21),
        ] {
            assert!(Effective::checked(cpu, memory, n).is_err());
        }
        Ok(())
    }

    #[test]
    fn bytes_include_assignment_and_compact_json_overhead() -> Result<()> {
        let d = Effective::checked(500, 64, 2)?;
        let mut job = Launch {
            pids: 64,
            ..Default::default()
        };
        job.env = vec![format!("A={}", "é".repeat(127))];
        assert!(d.admits(&job));
        job.env[0].push('x');
        assert!(!d.admits(&job));
        job.env = (0..16).map(|i| format!("K{i}=v")).collect();
        assert!(d.admits(&job));
        job.env.push("EXTRA=v".into());
        assert!(!d.admits(&job));
        job.env = (0..4)
            .map(|i| format!("K{i}={}", "x".repeat(249)))
            .collect();
        job.env[0].push_str("abc");
        assert_eq!(serde_json::to_vec(&job.env)?.len(), 1024);
        assert!(d.admits(&job));
        job.env[1].push('"');
        assert!(!d.admits(&job));
        Ok(())
    }

    #[test]
    fn minimum_port_is_the_target_not_the_host_port() -> Result<()> {
        let d = Effective::checked(500, 64, 2)?;
        for (port, allowed) in [(1023, false), (1024, true), (65535, true)] {
            let job = Launch {
                network: Some("private".into()),
                name: Some("web".into()),
                publish: Some(format!("127.0.0.1:18080:{port}")),
                pids: 64,
                ..Default::default()
            };
            assert_eq!(d.admits(&job), allowed);
        }
        Ok(())
    }
}
